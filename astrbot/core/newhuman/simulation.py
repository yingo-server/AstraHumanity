"""Simulated line: boundary and extraction, re-exported for the newhuman layer.

The primitives live in ``astrbot.core.sim_boundary`` (host-neutral, stdlib
only) so the host can set the per-turn nonce without importing newhuman
internals; this module adds the newhuman-side fact recorder.
"""

from __future__ import annotations

from typing import Any

from astrbot.core.sim_boundary import (  # noqa: F401  (re-exported)
    BOUNDARY_END_PREFIX,
    BOUNDARY_PREFIX,
    BOUNDARY_SUFFIX,
    MODES,
    NON_ROLE_PREFIXES,
    ROLE_PREFIX_MAX_CHARS,
    SimExtraction,
    begin_marker,
    clear_sim_nonce,
    end_marker,
    extract_simulated_line,
    get_sim_nonce,
    new_sim_nonce,
    set_sim_nonce,
    sim_format_instruction,
    strip_role_prefix,
)


async def record_sim_fact(
    *,
    outcome: str,
    reason: str,
    bounded: bool,
    raw_chars: int,
    event: Any = None,
    db_helper: Any = None,
    a_ok: bool = False,
    a_chars: int = 0,
) -> None:
    """Append one ``sim_line`` fact (best effort, never raises).

    ``a_ok``/``a_chars`` describe the dual-phase persona digest written in the
    same completion (always False/0 outside ``chat_context_mode=dual_phase``):
    the digest text itself is never logged, only whether it was well-formed and
    how long it was.

    The newhuman layer must stay importable without the host, so the ledger
    import is lazy and fully guarded; in a host-less test the call is a no-op.
    """
    try:
        import sys

        if db_helper is None:
            core_mod = sys.modules.get("astrbot.core")
            db_helper = getattr(core_mod, "db_helper", None)
        if db_helper is None:
            return
        from astrbot.core.fact_ledger import FACT_SIM_LINE, build_fact, record_fact

        fields = build_fact(
            kind=FACT_SIM_LINE,
            event=event,
            action=outcome,
            reason=reason or None,
            stage="simulation",
            trust="system",
            payload={
                "bounded": bool(bounded),
                "raw_chars": int(raw_chars),
                "a_ok": bool(a_ok),
                "a_chars": int(a_chars),
            },
        )
        await record_fact(db_helper, **fields)
    except Exception:
        return
