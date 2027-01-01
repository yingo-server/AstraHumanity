"""Outbound reply guard: deterministic checks applied to every reply.

The guard is intentionally model-agnostic and always on (zero trust on model
output): before a reply leaves the pipeline it is checked for accidental
duplication (the same sentence emitted twice) and for echoing the user's
message back verbatim. Every check records a structured probe log line, one
immutable fact row in the bottom ledger (``fact_events``) and one hourly
counter row (``reply_guard_stats``, a derived view).
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from astrbot.core import logger
from astrbot.core.platform.message_session import platform_id_of

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
_STRIP_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def _norm(text: str) -> str:
    return _STRIP_RE.sub("", (text or "")).lower()


def collapse_repeated_text(text: str) -> tuple[str, bool]:
    """Collapse immediately repeated sentences or whole-reply duplication.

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
    if len(stripped) <= 300:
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


def reply_guard_enabled(config: Any) -> bool:
    """Whether the outbound reply guard is enabled in a profile config.

    Reads ``newhuman.reply_guard.enable`` (default ``True``); anything
    unexpected falls back to enabled so the guard stays always-on unless the
    operator explicitly turned it off.
    """
    if not isinstance(config, dict):
        return True
    newhuman = config.get("newhuman")
    guard = newhuman.get("reply_guard") if isinstance(newhuman, dict) else None
    if not isinstance(guard, dict) or "enable" not in guard:
        return True
    value = guard["enable"]
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def apply_reply_guard(event: Any, result: Any) -> dict[str, Any]:
    """Sanitize an outbound reply chain in place and log a probe line.

    Args:
        event: The message event whose result will be decorated.
        result: The event result holding the outbound ``chain``.

    Returns:
        Probe payload (``dup_removed``, ``echo``, ``empty``, ``length``).
    """
    probe: dict[str, Any] = {
        "dup_removed": False,
        "echo": False,
        "empty": False,
        "length": 0,
        "action": "pass",
        "flags": [],
        "fingerprint": "",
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
    probe["action"] = "collapse" if probe["dup_removed"] else "pass"

    logger.info(
        "reply_guard | umo=%s | dup_removed=%s | echo=%s | empty=%s | len=%d | fp=%s",
        getattr(event, "unified_msg_origin", ""),
        probe["dup_removed"],
        probe["echo"],
        probe["empty"],
        probe["length"],
        probe["fingerprint"],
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
    await record_event_fact(
        db_helper,
        kind=FACT_REPLY_GUARD,
        event=event,
        action=str(probe.get("action") or "pass"),
        reason=",".join(flags) if flags else None,
        stage="result_decorate",
        trust=TRUST_SYSTEM,
        payload={
            "dup_removed": bool(probe.get("dup_removed")),
            "echo": bool(probe.get("echo")),
            "empty": bool(probe.get("empty")),
            "length": int(probe.get("length") or 0),
            "fingerprint": probe.get("fingerprint") or "",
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
