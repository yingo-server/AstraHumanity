"""Bottom fact ledger: one append-only row per observation.

This is the lowest information layer of the runtime.  Gateway boundaries,
outbound probes and trust decisions write rows here; every aggregate
(``reply_guard_stats``, dashboard overview, future panels) is a derived view
over these facts.

Rules:

* Writes are append-only and best-effort -- a ledger write never raises into
  the caller and never blocks a turn on failure.
* Every row carries the session identity decomposed from the UMO
  (``platform_id`` / ``message_type`` / ``session_id``) so upper layers never
  re-parse the UMO string themselves.
* Every row carries a ``trust`` label naming where the observation came from.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from astrbot.core import logger
from astrbot.core.platform.message_session import split_umo

# Fact kinds -------------------------------------------------------------
FACT_GATEWAY_INBOUND = "gateway_inbound"
FACT_GATEWAY_OUTBOUND = "gateway_outbound"
FACT_REPLY_GUARD = "reply_guard"
FACT_TRUST = "trust"
FACT_TOOL_CALL = "tool_call"
FACT_CRON_RUN = "cron_run"
FACT_KB_RETRIEVAL = "kb_retrieval"
FACT_SIM_LINE = "sim_line"
FACT_PLUGIN_HANDLER = "plugin_handler"

# Trust labels -----------------------------------------------------------
TRUST_OPERATOR = "operator"
"""Operator acting through WebUI / CLI / cron -- trusted by definition."""
TRUST_ADMIN = "admin"
"""Platform-side group/channel administrator."""
TRUST_MEMBER = "member"
"""Ordinary platform user."""
TRUST_PLUGIN = "plugin"
"""Plugin- or tool-originated behaviour."""
TRUST_SYSTEM = "system"
"""Runtime's own probes and bookkeeping."""

_MAX_FIELD = 255


def _clip(value: Any, limit: int = _MAX_FIELD) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def session_fields(umo: str | None) -> dict[str, str]:
    """Decompose a UMO (``platform_id:message_type:session_id``) once, here.

    Returns a dict with only the keys that could be derived; malformed input
    yields just ``{"umo": <raw>}`` so nothing is lost.
    """
    if not umo:
        return {}
    raw = str(umo)
    parts = split_umo(raw)
    if parts is None:
        return {"umo": raw}
    platform_id, message_type, session_id = parts
    return {
        "umo": raw,
        "platform_id": platform_id,
        "message_type": message_type,
        "session_id": session_id,
    }


def trust_of_event(event: Any) -> str:
    """Classify the trust level of the sender that produced ``event``."""
    role = str(getattr(event, "role", "") or "").strip().lower()
    if role == "admin":
        return TRUST_ADMIN
    return TRUST_MEMBER


def trace_id_of(event: Any) -> str | None:
    """Best-effort trace id for an event (``None`` when unavailable)."""
    trace = getattr(event, "trace", None)
    value = getattr(trace, "trace_id", None)
    return _clip(value, 64)


def build_fact(
    *,
    kind: str,
    event: Any = None,
    umo: str | None = None,
    action: str | None = None,
    reason: str | None = None,
    stage: str | None = None,
    trust: str | None = None,
    payload: dict | None = None,
) -> dict[str, Any]:
    """Build an ``insert_fact_event`` kwargs dict from an event (or bare umo)."""
    if umo is None and event is not None:
        umo = getattr(event, "unified_msg_origin", None)
    fields: dict[str, Any] = {"kind": kind}
    fields.update(session_fields(umo))
    if event is not None:
        fields["trust"] = trust or trust_of_event(event)
        fields["trace_id"] = trace_id_of(event)
    elif trust:
        fields["trust"] = trust
    fields["stage"] = _clip(stage, 64)
    fields["action"] = _clip(action, 32)
    fields["reason"] = _clip(reason)
    if payload:
        fields["payload"] = payload
    return {k: v for k, v in fields.items() if v is not None}


async def record_fact(db_helper: Any, **kwargs: Any) -> int | None:
    """Append one fact row; never raises (returns ``None`` on failure)."""
    if db_helper is None:
        return None
    try:
        return await db_helper.insert_fact_event(**kwargs)
    except Exception:
        logger.debug("fact ledger write failed: kind=%s", kwargs.get("kind"))
        return None


async def record_event_fact(
    db_helper: Any,
    *,
    kind: str,
    event: Any,
    action: str | None = None,
    reason: str | None = None,
    stage: str | None = None,
    trust: str | None = None,
    payload: dict | None = None,
    ts: datetime | None = None,
) -> int | None:
    """Convenience wrapper: build the fact from an event and append it."""
    fields = build_fact(
        kind=kind,
        event=event,
        action=action,
        reason=reason,
        stage=stage,
        trust=trust,
        payload=payload,
    )
    if ts is not None:
        fields["ts"] = ts
    return await record_fact(db_helper, **fields)


def utc_now_naive() -> datetime:
    """Current UTC time as a naive datetime (storage convention)."""
    return datetime.now(UTC).replace(tzinfo=None)


# Retention -----------------------------------------------------------------

#: How often the retention pass runs once the runtime is up (6 hours).
FACT_RETENTION_INTERVAL_SECONDS = 6 * 60 * 60

#: Retention window used when ``newhuman.facts_retention_days`` is unset.
#: Mirrors the documented default in ``DEFAULT_CONFIG`` (30 days); ``0`` means
#: "never clean up" and is only honoured when written explicitly.
DEFAULT_FACTS_RETENTION_DAYS = 30


async def cleanup_old_facts(db_helper: Any, days: int) -> int:
    """Delete fact rows older than ``days`` days; return the row count removed.

    ``days <= 0`` disables retention entirely (no database access).  The
    ledger is append-only for writers, but it is a bounded cache for readers:
    anything older than the retention window is dropped here.  Failures are
    logged at debug level and reported as ``0`` -- cleanup never raises into
    the caller.
    """
    if db_helper is None:
        return 0
    try:
        retention_days = int(days)
    except (TypeError, ValueError):
        return 0
    if retention_days <= 0:
        return 0

    try:
        # Lazy imports: this module is also loaded in lightweight environments
        # that only ship SQLAlchemy/aiosqlite without the full host runtime.
        from sqlalchemy import delete as sa_delete

        from astrbot.core.db.po import FactEvent

        cutoff = utc_now_naive() - timedelta(days=retention_days)
        async with db_helper.get_db() as session:
            # ORM-level delete: SQLAlchemy renders the bound datetime for the
            # dialect, which avoids the deprecated ``sqlite3`` datetime adapter
            # that ``text()`` + a Python datetime would go through.
            result = await session.execute(
                sa_delete(FactEvent).where(FactEvent.ts < cutoff)
            )
            await session.commit()
        rowcount = getattr(result, "rowcount", None)
        deleted = int(rowcount) if rowcount is not None else 0
        if deleted > 0:
            logger.debug(
                "fact retention removed %s rows older than %s (days=%s)",
                deleted,
                cutoff.isoformat(timespec="seconds"),
                retention_days,
            )
        return max(deleted, 0)
    except Exception:
        logger.debug("fact retention cleanup failed", exc_info=True)
        return 0


async def run_fact_retention(
    db_helper: Any,
    retention_days_getter: Callable[[], Any],
    *,
    interval_seconds: float = FACT_RETENTION_INTERVAL_SECONDS,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Periodically apply the ``newhuman.facts_retention_days`` window.

    Runs one pass right after startup and then every ``interval_seconds``.
    The getter is re-read on every pass so a config change takes effect
    without a restart; a getter that raises (config unavailable) or returns a
    non-positive value simply skips cleanup for that pass.  ``stop_event``
    lets the owner ask the loop to finish; task cancellation also works.
    """
    stopper = stop_event or asyncio.Event()
    while not stopper.is_set():
        days = 0
        try:
            days = int(retention_days_getter() or 0)
        except Exception:
            logger.debug("facts_retention_days unavailable", exc_info=True)
        if days > 0:
            await cleanup_old_facts(db_helper, days)

        try:
            await asyncio.wait_for(stopper.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue
