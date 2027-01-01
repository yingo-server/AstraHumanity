"""Overview probes block: counts per probe kind/action in the window."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from astrbot.dashboard.services.stat_service import StatService


def _service(db) -> StatService:
    return StatService(db_helper=db, core_lifecycle=MagicMock(), config={})


def _ago(delta: timedelta) -> datetime:
    return datetime.now(UTC).replace(tzinfo=None) - delta


async def _fact(db, kind, action=None, delta=timedelta(minutes=1), reason=None):
    await db.insert_fact_event(kind=kind, ts=_ago(delta), action=action, reason=reason)


def _zero_probes() -> dict:
    return {
        "tool_call": {"total": 0, "ok": 0, "error": 0},
        "cron_run": {
            "total": 0,
            "completed": 0,
            "failed": 0,
            "cancelled": 0,
            "dispatched": 0,
        },
        "kb_retrieval": {"total": 0, "ok": 0, "empty": 0, "error": 0},
        "sim_line": {"total": 0, "ok": 0, "fail": 0},
        "gateway": {"total": 0, "inbound": 0, "outbound": 0},
    }


@pytest.mark.asyncio
async def test_overview_empty_database_probes_shape(temp_db):
    probes = (await _service(temp_db).get_usage_overview("24h"))["probes"]
    assert probes == _zero_probes()


@pytest.mark.asyncio
async def test_overview_probes_counts_by_kind_and_action(temp_db):
    await _fact(temp_db, "tool_call", "ok")
    await _fact(temp_db, "tool_call", "ok")
    await _fact(temp_db, "tool_call", "error")
    await _fact(temp_db, "cron_run", "completed")
    await _fact(temp_db, "cron_run", "failed")
    await _fact(temp_db, "cron_run", "cancelled")
    await _fact(temp_db, "kb_retrieval", "ok")
    await _fact(temp_db, "kb_retrieval", "ok")
    await _fact(temp_db, "kb_retrieval", "empty")
    await _fact(temp_db, "sim_line", "ok")
    await _fact(temp_db, "sim_line", "ok")
    await _fact(temp_db, "sim_line", "fail")
    for _ in range(3):
        await _fact(temp_db, "gateway_inbound", "accept")
    for _ in range(2):
        await _fact(temp_db, "gateway_outbound", "sent")

    probes = (await _service(temp_db).get_usage_overview("24h"))["probes"]

    assert probes == {
        "tool_call": {"total": 3, "ok": 2, "error": 1},
        "cron_run": {
            "total": 3,
            "completed": 1,
            "failed": 1,
            "cancelled": 1,
            "dispatched": 0,
        },
        "kb_retrieval": {"total": 3, "ok": 2, "empty": 1, "error": 0},
        "sim_line": {"total": 3, "ok": 2, "fail": 1},
        "gateway": {"total": 5, "inbound": 3, "outbound": 2},
    }


@pytest.mark.asyncio
async def test_overview_probes_counts_sim_line_ok_and_fail_with_reason(temp_db):
    await _fact(temp_db, "sim_line", "ok")
    await _fact(temp_db, "sim_line", "ok")
    await _fact(temp_db, "sim_line", "fail", reason="empty_extraction")
    await _fact(temp_db, "sim_line", "fail", delta=timedelta(hours=30))

    day = (await _service(temp_db).get_usage_overview("24h"))["probes"]
    week = (await _service(temp_db).get_usage_overview("7d"))["probes"]

    assert day["sim_line"] == {"total": 3, "ok": 2, "fail": 1}
    assert week["sim_line"] == {"total": 4, "ok": 2, "fail": 2}


@pytest.mark.asyncio
async def test_overview_probes_sim_line_unknown_action_counts_only_in_total(temp_db):
    await _fact(temp_db, "sim_line", "skipped")

    probes = (await _service(temp_db).get_usage_overview("24h"))["probes"]

    assert probes["sim_line"] == {"total": 1, "ok": 0, "fail": 0}


@pytest.mark.asyncio
async def test_overview_probes_ignore_other_kinds_and_old_rows(temp_db):
    await _fact(temp_db, "reply_guard", "pass")
    await _fact(temp_db, "gateway_inbound", "accept", delta=timedelta(hours=30))
    await _fact(temp_db, "tool_call", "ok")

    day = (await _service(temp_db).get_usage_overview("24h"))["probes"]
    week = (await _service(temp_db).get_usage_overview("7d"))["probes"]

    assert day["tool_call"]["total"] == 1
    assert day["gateway"]["total"] == 0
    assert week["gateway"]["inbound"] == 1


@pytest.mark.asyncio
async def test_overview_probes_unknown_action_counts_only_in_total(temp_db):
    await _fact(temp_db, "tool_call", "weird")

    probes = (await _service(temp_db).get_usage_overview("24h"))["probes"]

    assert probes["tool_call"] == {"total": 1, "ok": 0, "error": 0}
