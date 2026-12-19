"""NewHuman persona-governance plugin for AstrBot (fork of the v2 core).

Wires the NewHuman core logic (RFC-0001: derive persona state each turn,
rule gate the candidate, systemic issues -> memo ledger) into AstrBot's
existing hooks:
  - ``on_llm_request``: inject PersonaState (constraints / facts / style).
  - ``on_llm_response``: run rule_gate on the completion; refuse injection.
  - ``event_message_type(ALL)``: append the observed member line (a "member"
    style sample candidate, `published` only when not refused).
  - commands ``nh_rule`` / ``nh_fact`` / ``nh_memos`` for operators.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, register

from .gate import rule_gate
from .persona import DialogueEntry, derive


def _data_dir() -> str:
    try:
        from astrbot.api.star import StarTools

        return str(StarTools.get_data_dir("newhuman_governance"))
    except Exception:  # pragma: no cover - defensive, older AstrBot
        base = os.environ.get("ASTRBOT_DATA_DIR") or "data"
        path = os.path.join(base, "plugin_data", "newhuman_governance")
        os.makedirs(path, exist_ok=True)
        return path


class _Store:
    """Per-session ledger persisted to a small JSON file."""

    def __init__(self) -> None:
        self.dir = _data_dir()
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, "ledger.json")
        self.data: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _flush(self) -> None:
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError as exc:  # pragma: no cover
            logger.warning(f"[newhuman_governance] persist failed: {exc}")

    def session(self, sid: str) -> dict:
        return self.data.setdefault(
            sid, {"dialogue": [], "memos": [], "style": []}
        )

    def save(self) -> None:
        self._flush()


@register(
    "newhuman_governance",
    "NewHuman",
    "Persona governance (derived PersonaState, rule gate, memo ledger)",
    "0.2.0",
)
class NewHumanGovernance(Star):
    def __init__(self, context: Context) -> None:
        super().__init__(context)
        self.store = _Store()

    # -- helpers ---------------------------------------------------------
    def _entries(self, sid: str) -> list[DialogueEntry]:
        out: list[DialogueEntry] = []
        for item in self.store.session(sid)["dialogue"]:
            out.append(
                DialogueEntry(
                    id=item.get("id", ""),
                    session_id=sid,
                    role=item.get("role", "system"),
                    text=item.get("text", ""),
                    turn_id=item.get("turn_id", ""),
                    created_at=item.get("created_at", ""),
                    published=bool(item.get("published", False)),
                    drill=bool(item.get("drill", False)),
                )
            )
        return out

    def _append_dialogue(self, sid: str, role: str, text: str, *, published: bool) -> None:
        text = (text or "").strip()
        if not text:
            return
        sess = self.store.session(sid)
        sess["dialogue"].append(
            {
                "id": f"{role}-{int(time.time() * 1000)}",
                "role": role,
                "text": text[:2000],
                "published": published,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
        # keep the ledger bounded
        if len(sess["dialogue"]) > 400:
            del sess["dialogue"][:-400]
        self.store.save()

    def _state(self, sid: str, sender: str = ""):
        entries = self._entries(sid)
        recent = [e.text for e in entries if e.role == "member"][-8:]
        state = derive(entries, mode="chat", sender=sender, situation=recent)
        return state

    # -- hooks -----------------------------------------------------------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def observe(self, event: AstrMessageEvent) -> None:
        """Record the member's message as a style-sample candidate."""
        text = (event.get_message_str() or "").strip()
        if not text:
            return
        self._append_dialogue(event.unified_msg_origin, "member", text, published=True)

    @filter.on_llm_request()
    async def inject_governance(
        self, event: AstrMessageEvent, req: ProviderRequest
    ) -> None:
        """RFC-0001 I1/I2: derive PersonaState and inject it into the request."""
        sid = event.unified_msg_origin
        sender = event.get_sender_name() or event.get_sender_id() or ""
        state = self._state(sid, sender)
        blob = (
            "\n\n[NewHuman PersonaState — 每轮派生]\n"
            f"约束账本（必须遵守）：\n{self._bullets(state.constraints)}\n"
            f"命题事实（不得臆造超出）：\n{self._bullets(state.facts)}\n"
            f"风格正样本（仅作参照，不得照抄）：\n{self._bullets(state.style_samples)}\n"
            "规则：约束必须遵守；事实不得臆造超出；风格仅作参照，不得照抄内容。"
        )
        req.system_prompt = (req.system_prompt or "") + blob

    @filter.on_llm_response()
    async def gate_response(
        self, event: AstrMessageEvent, response: LLMResponse
    ) -> None:
        """RFC-0001 I3/I11: rule-gate the candidate; refuse injection + memo."""
        sid = event.unified_msg_origin
        candidate = ""
        try:
            candidate = response.completion_text or ""
        except Exception:  # pragma: no cover
            candidate = ""
        if not candidate.strip():
            return
        decision = rule_gate(candidate)
        if decision.decision == "refuse":
            # record a memo (systemic governance violations have one)
            sess = self.store.session(sid)
            sess["memos"].append(
                {
                    "id": f"memo-{int(time.time() * 1000)}",
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "category": decision.category,
                    "recurrence": decision.recurrence,
                    "reason": decision.reason,
                    "memo": decision.memo,
                    "status": "pending",
                }
            )
            if len(sess["memos"]) > 200:
                del sess["memos"][:-200]
            self.store.save()
            logger.warning(
                f"[newhuman_governance] gate refused candidate: {decision.reason}"
            )
            # refuse = do not publish; replace the completion with empty text.
            try:
                response.completion_text = ""
            except Exception:  # pragma: no cover
                pass
            # stop the event so downstream stages do not send an empty message
            event.stop_event()
        elif decision.decision == "replace" and decision.final_text:
            try:
                response.completion_text = decision.final_text
            except Exception:  # pragma: no cover
                pass

    # -- operator commands ----------------------------------------------
    @filter.command("nh_rule")
    async def add_rule(self, event: AstrMessageEvent, text: str = "") -> None:
        """Record an operator constraint (persona ledger)."""
        text = (text or "").strip()
        if not text:
            yield event.plain_result("用法：/nh_rule <约束内容>")
            return
        self._append_dialogue(event.unified_msg_origin, "operator", text, published=False)
        yield event.plain_result(f"[NewHuman] 已记录约束：{text}")

    @filter.command("nh_fact")
    async def add_fact(self, event: AstrMessageEvent, text: str = "") -> None:
        """Record an operator proposition fact."""
        text = (text or "").strip()
        if not text:
            yield event.plain_result("用法：/nh_fact <事实内容>")
            return
        self._append_dialogue(event.unified_msg_origin, "operator", text, published=False)
        yield event.plain_result(f"[NewHuman] 已记录事实：{text}")

    @filter.command("nh_memos")
    async def list_memos(self, event: AstrMessageEvent) -> None:
        """Show pending governance memos."""
        memos = [m for m in self.store.session(event.unified_msg_origin)["memos"] if m.get("status") == "pending"]
        if not memos:
            yield event.plain_result("[NewHuman] 没有待处理的 Memo。")
            return
        lines = [f"- [{m['category']}] {m.get('reason', '')}" for m in memos[-10:]]
        yield event.plain_result("[NewHuman] 待处理 Memo：\n" + "\n".join(lines))

    @staticmethod
    def _bullets(items: list[str]) -> str:
        return "\n".join(f"- {v}" for v in items) if items else "(无)"
