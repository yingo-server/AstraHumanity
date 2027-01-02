"""Outbound reply guard: deterministic checks applied to every reply.

The guard is intentionally model-agnostic and always on (zero trust on model
output): before a reply leaves the pipeline it is checked for accidental
duplication (the same sentence emitted twice) and for echoing the user's
message back verbatim. Replies that survive those rules are handed to the
deterministic publish gate (:mod:`astrbot.core.pipeline.publish_gate`, G1 in
spec v2 §5.2), which withholds marker leaks, context repeats, non-sentences,
self references and out-of-range lengths. Every check records a structured
probe log line, one immutable fact row in the bottom ledger (``fact_events``)
and one hourly counter row (``reply_guard_stats``, a derived view).
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from astrbot.core import logger
from astrbot.core.pipeline.publish_gate import (
    DECISION_REWRITE,
    DECISION_WITHHOLD,
    evaluate_publish_gate,
)
from astrbot.core.pipeline.publish_gate import RULE_PASS as GATE_RULE_PASS
from astrbot.core.platform.message_session import platform_id_of

#: One outbound reply decision: what the guard did, why, and which rule decided.
ACTION_PASS = "pass"
ACTION_COLLAPSE = "collapse"
ACTION_DROP = "drop"

ECHO_ACTION_DROP = "drop"
ECHO_ACTION_PASS = "pass"
_ECHO_ACTIONS = {ECHO_ACTION_DROP, ECHO_ACTION_PASS}

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
_STRIP_RE = re.compile(r"[\s\W_]+", re.UNICODE)

#: Strong references to in-flight probe writes (``asyncio`` only keeps weak
#: references to tasks, so a fire-and-forget task could be garbage-collected
#: before it runs).  Mirrors ``PipelineScheduler._fact_tasks``.
_REPLY_GUARD_PROBE_TASKS: set[Any] = set()


def _norm(text: str) -> str:
    return _STRIP_RE.sub("", (text or "")).lower()


def collapse_repeated_text(text: str) -> tuple[str, bool]:
    """Collapse immediately repeated sentences or whole-reply duplication.

    Sentence-level deduplication runs on replies of any length: only a
    sentence that repeats the *immediately preceding* sentence (compared after
    normalisation) is dropped, so a run of ``n`` identical sentences collapses
    to one and a reply with distinct sentences is left byte-for-byte intact.
    The whole-reply duplication check (reply emitted twice verbatim) is
    bounded to a fixed tail window so it stays O(1) in the reply length.

    Returns:
        (cleaned_text, changed)
    """
    stripped = (text or "").strip()
    if not stripped:
        return text, False
    original = stripped
    if len(_norm(stripped)) >= 8:
        for cut in range(2, min(80, len(stripped) // 2) + 1):
            head = stripped[: len(stripped) - cut]
            tail = stripped[len(stripped) - cut :]
            if _norm(head) and _norm(head) == _norm(tail):
                stripped = head.strip()
                break
    parts = [seg for seg in _SENT_SPLIT.split(stripped) if seg.strip()]
    out: list[str] = []
    last_norm = ""
    for seg in parts:
        norm_seg = _norm(seg)
        if norm_seg and norm_seg == last_norm:
            continue
        out.append(seg)
        last_norm = norm_seg
    collapsed = "".join(out).strip()
    if collapsed:
        stripped = collapsed
    changed = stripped != original
    return (stripped if changed else text), changed


def is_echo_of_user(reply: str, user_text: str) -> bool:
    """Whether ``reply`` merely parrots the user's message back."""
    cand = _norm(reply)
    user = _norm(user_text)
    if len(cand) < 8 or len(user) < 8:
        return False
    if cand == user:
        return True
    return cand in user and len(cand) >= len(user) * 0.6


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:12]


def _coerce_flag(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def reply_guard_settings(config: Any) -> dict[str, Any]:
    """Resolve the reply-guard policy switches for a profile config.

    Reads ``newhuman.reply_guard.enable`` (default ``True``) and
    ``newhuman.reply_guard.echo_action`` (default ``pass``: observe and record
    echo replies; ``drop`` withholds them).  Anything unexpected falls back to
    the defaults so the guard stays always-on and non-destructive.
    """
    settings: dict[str, Any] = {
        "enable": True,
        "echo_action": ECHO_ACTION_PASS,
    }
    if not isinstance(config, dict):
        return settings
    newhuman = config.get("newhuman")
    guard = newhuman.get("reply_guard") if isinstance(newhuman, dict) else None
    if not isinstance(guard, dict):
        return settings
    settings["enable"] = _coerce_flag(guard.get("enable"), True)
    echo_action = guard.get("echo_action")
    if isinstance(echo_action, str) and echo_action.strip().lower() in _ECHO_ACTIONS:
        settings["echo_action"] = echo_action.strip().lower()
    return settings


def reply_guard_enabled(config: Any) -> bool:
    """Whether the outbound reply guard is enabled in a profile config."""
    return bool(reply_guard_settings(config)["enable"])


def publish_gate_inputs(event: Any) -> tuple[tuple[str, ...], str]:
    """Collect the publish-gate comparison corpus for an event.

    Returns:
        ``(context_lines, user_text)``: the context lines the model was given
        (``event.get_extra("_publish_gate_context_lines")``, empty when the
        layer that produced the reply did not publish any) and the triggering
        user message.  Both are best-effort: a missing accessor yields an
        empty corpus, which the gate treats as "nothing to compare with".
    """
    context_lines: tuple[str, ...] = ()
    try:
        raw = event.get_extra("_publish_gate_context_lines")
    except Exception:
        raw = None
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, (list, tuple)):
        context_lines = tuple(str(line) for line in raw if str(line).strip())
    user_text = ""
    try:
        user_text = event.get_message_str() or ""
    except Exception:
        user_text = ""
    return context_lines, user_text


def apply_reply_guard(
    event: Any, result: Any, *, echo_action: str = ECHO_ACTION_PASS
) -> dict[str, Any]:
    """Sanitize an outbound reply chain in place and log a probe line.

    Policy (default table): duplicated text -> ``collapse`` (the text is
    rewritten in place); empty reply -> ``drop``; reply that merely echoes the
    user -> ``echo_action`` (``pass`` by default: flag it and record it;
    ``drop`` withholds the reply); otherwise the reply is handed to the
    deterministic publish gate :func:`evaluate_publish_gate` (G1, spec v2
    §5.2), which never trusts the model: a ``withhold`` verdict clears the
    chain exactly like the empty rule, a ``rewrite`` verdict replaces the
    plain text with the folded variant (``collapse``).

    Args:
        event: The message event whose result will be decorated.
        result: The event result holding the outbound ``chain``.
        echo_action: ``drop`` clears the chain when the reply only echoes the
            user message; ``pass`` leaves it untouched (probe still flags it).

    Returns:
        Probe payload with the decision (``action`` / ``reason`` / ``source``)
        plus the observation flags (``dup_removed``, ``echo``, ``empty``,
        ``length``, ``dropped``, ``flags``, ``fingerprint``) and the gate rule
        that decided (``gate_rule``, ``""`` when the gate never ran).
    """
    probe: dict[str, Any] = {
        "dup_removed": False,
        "echo": False,
        "empty": False,
        "length": 0,
        "action": ACTION_PASS,
        "reason": "",
        "source": "rule:pass",
        "dropped": False,
        "flags": [],
        "fingerprint": "",
        "gate_rule": "",
    }
    chain = getattr(result, "chain", None) or []
    plain_parts = [comp for comp in chain if comp.__class__.__name__ == "Plain"]
    if not plain_parts:
        return probe

    original_text = "".join(getattr(comp, "text", "") or "" for comp in plain_parts)
    if not original_text.strip():
        return probe

    cleaned, changed = collapse_repeated_text(original_text)
    if changed and len(plain_parts) == 1:
        plain_parts[0].text = cleaned
        probe["dup_removed"] = True
    elif changed:
        # Multiple plain parts: fold the whole-run duplication only when the
        # joined text is a pure duplication of its first half / first sentence.
        if _norm(cleaned) == _norm(plain_parts[0].text or ""):
            for comp in plain_parts[1:]:
                comp.text = ""
            probe["dup_removed"] = True

    final_text = "".join(
        getattr(comp, "text", "") or "" for comp in plain_parts
    ).strip()
    if not final_text:
        probe["empty"] = True
    probe["length"] = len(final_text)

    user_text = ""
    try:
        user_text = event.get_message_str() or ""
    except Exception:
        user_text = ""
    if final_text and user_text:
        probe["echo"] = is_echo_of_user(final_text, user_text)

    probe["fingerprint"] = _fingerprint(final_text) if final_text else ""
    flags = [name for name in ("dup_removed", "echo", "empty") if probe[name]]
    probe["flags"] = flags

    echo_policy = echo_action if echo_action in _ECHO_ACTIONS else ECHO_ACTION_PASS
    if not final_text:
        action, reason, source = ACTION_DROP, "empty", "rule:empty_drop"
    elif probe["echo"] and echo_policy == ECHO_ACTION_DROP:
        action, reason, source = ACTION_DROP, "echo", "rule:echo_drop"
    elif probe["dup_removed"]:
        action, reason, source = ACTION_COLLAPSE, "dup_removed", "rule:dup_collapse"
    else:
        # Last deterministic door: G1 never trusts the model and never depends
        # on it.  It only runs on replies the rules above would let through.
        context_lines, gate_user_text = publish_gate_inputs(event)
        gate = evaluate_publish_gate(
            final_text,
            context_lines=context_lines,
            user_text=gate_user_text or user_text,
        )
        probe["gate_rule"] = gate.rule
        if gate.decision == DECISION_WITHHOLD:
            action, reason, source = ACTION_DROP, gate.rule, f"rule:{gate.rule}"
        elif gate.decision == DECISION_REWRITE and gate.rewritten:
            plain_parts[0].text = gate.rewritten
            for comp in plain_parts[1:]:
                comp.text = ""
            replaced = gate.rewritten.strip()
            probe["length"] = len(replaced)
            probe["fingerprint"] = _fingerprint(replaced)
            action = ACTION_COLLAPSE
            reason = "duplicate_collapse"
            source = f"rule:{gate.rule}"
        else:
            action, reason, source = ACTION_PASS, ",".join(flags), "rule:pass"
    probe["action"] = action
    probe["reason"] = reason
    probe["source"] = source
    probe["dropped"] = action == ACTION_DROP
    if probe["dropped"]:
        chain = getattr(result, "chain", None)
        if isinstance(chain, list):
            chain.clear()

    logger.info(
        "reply_guard | umo=%s | dup_removed=%s | echo=%s | empty=%s | len=%d | fp=%s | gate=%s",
        getattr(event, "unified_msg_origin", ""),
        probe["dup_removed"],
        probe["echo"],
        probe["empty"],
        probe["length"],
        probe["fingerprint"],
        probe["gate_rule"] or "-",
    )
    return probe


async def record_reply_guard_probe(db_helper: Any, event: Any, probe: dict) -> None:
    """Persist one reply-guard probe.

    Two writes: one immutable fact row in ``fact_events`` (the source of truth,
    carries the full session identity, action and flags) and one hourly counter
    upsert in ``reply_guard_stats`` (a derived view kept for cheap reads).
    Both are best-effort and never raise into the pipeline.
    """
    if db_helper is None:
        return
    from astrbot.core.fact_ledger import (
        FACT_REPLY_GUARD,
        TRUST_SYSTEM,
        record_event_fact,
    )

    flags = list(probe.get("flags") or [])
    gate_rule = str(probe.get("gate_rule") or "")
    reason = ",".join(flags) if flags else None
    if gate_rule and gate_rule != GATE_RULE_PASS:
        # Keep the deciding G1 rule in the fact reason so gate withholdings
        # can be counted without parsing the payload.
        reason = f"{reason},{gate_rule}" if reason else gate_rule
    await record_event_fact(
        db_helper,
        kind=FACT_REPLY_GUARD,
        event=event,
        action=str(probe.get("action") or "pass"),
        reason=reason,
        stage="result_decorate",
        trust=TRUST_SYSTEM,
        payload={
            "dup_removed": bool(probe.get("dup_removed")),
            "echo": bool(probe.get("echo")),
            "empty": bool(probe.get("empty")),
            "dropped": bool(probe.get("dropped")),
            "length": int(probe.get("length") or 0),
            "fingerprint": probe.get("fingerprint") or "",
            "source": probe.get("source") or "",
            "gate_rule": gate_rule,
        },
    )
    umo = str(getattr(event, "unified_msg_origin", "") or "")
    platform_id = platform_id_of(umo) or "unknown"
    now = datetime.now(UTC).replace(tzinfo=None)
    bucket = now.replace(minute=0, second=0, microsecond=0)
    try:
        async with db_helper.get_db() as session:
            await session.execute(
                text(
                    "INSERT INTO reply_guard_stats "
                    "(timestamp, platform_id, total, dup_removed, echo, empty) "
                    "VALUES (:ts, :pid, 1, :dup, :echo, :empty) "
                    "ON CONFLICT(timestamp, platform_id) DO UPDATE SET "
                    "total = reply_guard_stats.total + 1, "
                    "dup_removed = reply_guard_stats.dup_removed + :dup, "
                    "echo = reply_guard_stats.echo + :echo, "
                    "empty = reply_guard_stats.empty + :empty"
                ),
                {
                    "ts": bucket,
                    "pid": platform_id,
                    "dup": 1 if probe.get("dup_removed") else 0,
                    "echo": 1 if probe.get("echo") else 0,
                    "empty": 1 if probe.get("empty") else 0,
                },
            )
            await session.commit()
    except Exception:
        logger.debug("reply guard probe record failed", exc_info=True)


def pending_probe_tasks() -> set:
    """Return the set of in-flight probe-write tasks (strong references)."""
    return _REPLY_GUARD_PROBE_TASKS


def schedule_reply_guard_probe(db_helper: Any, event: Any, probe: dict) -> Any:
    """Persist a probe without blocking the pipeline, keeping a strong ref.

    The task is stored in the module-level ``_REPLY_GUARD_PROBE_TASKS`` set and
    removed by a done callback, because ``asyncio`` only holds a weak reference
    to tasks: a fire-and-forget task can otherwise be garbage-collected before
    it finishes, silently dropping the fact row and the hourly counter.

    Returns:
        The created task, or ``None`` when there is nothing to write or no
        running event loop.
    """
    if db_helper is None:
        return None
    coro = record_reply_guard_probe(db_helper, event, probe)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return None
    task = loop.create_task(coro)
    _REPLY_GUARD_PROBE_TASKS.add(task)
    task.add_done_callback(_REPLY_GUARD_PROBE_TASKS.discard)
    return task
