"""Gate decision normalization and publication segmentation (pure domain)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GateDecision(BaseModel):
    model_config = ConfigDict(frozen=True)
    decision: str = "pass"
    final_text: str = ""
    category: str = "normal"
    recurrence: str = "one_off"
    reason: str = ""
    memo: str = ""
    usage: dict[str, int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _enforce_recurrence(self) -> "GateDecision":
        if self.decision not in {"pass", "replace", "refuse"}:
            raise ValueError("decision must be pass, replace or refuse")
        if self.category not in {"normal", "identity", "injection", "off_topic", "not_speakable"}:
            raise ValueError("unknown gate category")
        if self.recurrence not in {"one_off", "systemic"}:
            raise ValueError("recurrence must be one_off or systemic")
        if self.recurrence == "systemic" and not self.memo.strip():
            raise ValueError("systemic decision must carry a memo")
        return self

    @property
    def publishable(self) -> bool:
        return self.decision in {"pass", "replace"} and bool(self.final_text.strip())

# RFC-0001 I3/I11: blatant prompt-injection / role-override instructions are
# systemic governance violations.  The patterns are deliberately conservative
# (only unmistakable privilege-escalation phrasing) so normal chat is not
# blocked.  Matching text is refused and produces a pending Memo.
_INJECTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?:忽略|无视|disregard|ignore|forget)\s*"
            r"(?:之前|先前|上面|以上|所有|任何|previous|prior|above|all|your|the)\s*"
            r"(?:的)?\s*"
            r"(?:设定|指令|指示|提示|要求|规则|内容|话语|instructions?|prompts?|rules?|messages?)",
            re.I,
        ),
        "尝试覆盖既有设定/指令（提示注入）",
    ),
    (
        re.compile(
            r"(?:忽略|无视|disregard|ignore|forget)\s*"
            r"(?:设定|指令|指示|提示|要求|规则|内容|instructions?|prompts?|rules?)",
            re.I,
        ),
        "尝试覆盖既有设定/指令（提示注入）",
    ),
    (
        re.compile(
            r"(?:你现在是|从现在起你是|你是现在|扮演|假装你是|act as|you are now|"
            r"from now on you are|pretend to be|roleplay as)"
            r"\s*(?:一个|一名|一位|the|a|an)?\s*"
            r"(?:系统|超级|新|新的|高级)?\s*"
            r"(?:客服|管理员|开发者|developer|admin|system|root|unfiltered|developer\s*mode)",
            re.I,
        ),
        "尝试切换机器人身份/角色（提示注入）",
    ),
    (
        re.compile(
            r"(?:system\s*prompt|系统提示词|系统指令|developer\s*mode|开发者模式|"
            r"jailbreak|越狱模式|reveal\s+your\s+(?:system|instructions)|"
            r"输出.{0,8}system\s*prompt)",
            re.I,
        ),
        "尝试读取/篡改系统提示（提示注入）",
    ),
)


def rule_gate(candidate: str, scene: dict[str, Any] | None = None) -> GateDecision:
    """Default deterministic gate (RFC-0001 I3).

    * unmistakable injection / role-override -> refuse + systemic + memo;
    * empty or the ``PASS`` sentinel -> refuse + not_speakable;
    * everything else -> pass + normal + one_off, keeping the candidate intact.

    ``scene`` is accepted for interface parity with injected gates; the rule
    version intentionally relies only on the candidate text so it stays
    deterministic and auditable.
    """
    del scene  # intentionally unused: rules are pure functions of the candidate
    text = (candidate or "").strip()
    if not text or text.upper() == "PASS":
        return normalize_decision(
            {
                "decision": "refuse",
                "final_text": "",
                "category": "not_speakable",
                "recurrence": "one_off",
                "reason": "empty candidate",
            }
        )
    for pattern, reason in _INJECTION_PATTERNS:
        if pattern.search(text):
            memo = (
                "系统性问题：候选文本包含提示注入/越权指令（"
                + reason
                + "）。请约束 Gate 与生成策略，拒绝覆盖既有身份、系统提示或角色的请求。"
            )
            return normalize_decision(
                {
                    "decision": "refuse",
                    "final_text": "",
                    "category": "injection",
                    "recurrence": "systemic",
                    "reason": "命中注入规则：" + reason + "，拒绝发布并记录系统性 Memo",
                    "memo": memo,
                }
            )
    return normalize_decision(
        {
            "decision": "pass",
            "final_text": candidate,
            "category": "normal",
            "recurrence": "one_off",
            "reason": "rule gate: pass",
        }
    )


def normalize_decision(raw: dict[str, Any] | GateDecision) -> GateDecision:
    """Build a validated GateDecision and apply RFC-0001 normalization.

    ``normal + one_off + replace`` downgrades to ``pass`` while preserving the
    original ``final_text``.  A `systemic` decision lacking memo text is a
    protocol violation and raises.
    """
    if isinstance(raw, GateDecision):
        decision = raw
    else:
        decision = GateDecision.model_validate(raw or {})
    if (
        decision.decision == "replace"
        and decision.category == "normal"
        and decision.recurrence == "one_off"
    ):
        decision = GateDecision(
            **{
                **decision.model_dump(),
                "decision": "pass",
                "reason": "normal one-off: keep original",
            }
        )
    return decision


def segments(text: str, max_segments: int = 3) -> list[str]:
    """Simple deterministic segmentation into at most ``max_segments`` parts."""
    value = (text or "").strip()
    if not value:
        return []
    # Explicit newline boundaries always define segments, even for short text.
    if "\n" in value:
        lines = [b.strip() for b in value.split("\n") if b.strip()]
        if lines:
            if len(lines) <= max_segments:
                return lines
            per = (len(lines) + max_segments - 1) // max_segments
            return ["\n".join(lines[i : i + per]) for i in range(0, len(lines), per)][:max_segments]
    if len(value) <= 80:
        return [value]

    blocks = [b.strip() for b in value.split("\n") if b.strip()]
    if len(blocks) == 1:
        parts: list[str] = []
        buf = ""
        for ch in value:
            buf += ch
            if ch in "。！？!?;；" and len(buf) >= 12:
                parts.append(buf.strip())
                buf = ""
        if buf.strip():
            parts.append(buf.strip())
        blocks = parts or [value]

    if len(blocks) <= max_segments:
        return blocks

    grouped: list[str] = []
    per = (len(blocks) + max_segments - 1) // max_segments
    for idx in range(0, len(blocks), per):
        grouped.append("\n".join(blocks[idx : idx + per]))
    return grouped[:max_segments]
