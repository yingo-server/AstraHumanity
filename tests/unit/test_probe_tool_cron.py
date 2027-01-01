"""Probes: tool calls and cron runs write facts into the bottom ledger."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest


def _event():
    return SimpleNamespace(
        unified_msg_origin="aiocqhttp:GroupMessage:g1",
        role="member",
    )


@pytest.mark.asyncio
async def test_tool_call_fact_recorded(temp_db):
    from astrbot.core.astr_agent_runtime.tool_executor import _record_tool_call_fact

    run_context = SimpleNamespace(context=SimpleNamespace(event=_event()))
    tool = SimpleNamespace(name="web_search")

    task = _record_tool_call_fact(
        tool,
        run_context,
        outcome="error",
        error_type="TimeoutError",
        elapsed=1.5,
        db_helper=temp_db,
    )
    assert task is not None
    await task

    rows = await temp_db.list_fact_events(kind="tool_call")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "error"
    assert row.reason == "TimeoutError"
    assert row.payload == {"tool": "web_search", "duration_ms": 1500}
    assert row.umo == "aiocqhttp:GroupMessage:g1"
    assert row.platform_id == "aiocqhttp"
    assert row.session_id == "g1"


@pytest.mark.asyncio
async def test_tool_call_fact_never_raises(temp_db):
    from astrbot.core.astr_agent_runtime.tool_executor import _record_tool_call_fact

    class BrokenTool:
        @property
        def name(self):
            raise RuntimeError("boom")

    task = _record_tool_call_fact(
        BrokenTool(),
        SimpleNamespace(),
        outcome="ok",
        error_type=None,
        elapsed=0.01,
        db_helper=temp_db,
    )
    assert task is None


@pytest.mark.asyncio
async def test_cron_run_fact_recorded(temp_db):
    from astrbot.core.cron.manager import CronJobManager

    mgr = CronJobManager.__new__(CronJobManager)
    mgr.db = temp_db
    job = SimpleNamespace(
        job_id="job-1",
        job_type="active_agent",
        payload={"session": "aiocqhttp:GroupMessage:g9"},
        name="早报",
    )
    start = datetime.now(UTC) - timedelta(seconds=2)

    await mgr._record_cron_run_fact(job, "failed", "boom", start)

    rows = await temp_db.list_fact_events(kind="cron_run")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "failed"
    assert row.reason == "boom"
    assert row.umo == "aiocqhttp:GroupMessage:g9"
    assert row.platform_id == "aiocqhttp"
    assert row.payload["job_id"] == "job-1"
    assert row.payload["job_type"] == "active_agent"
    assert row.payload["duration_ms"] >= 1900


@pytest.mark.asyncio
async def test_cron_run_fact_without_session_and_long_error(temp_db):
    from astrbot.core.cron.manager import CronJobManager

    mgr = CronJobManager.__new__(CronJobManager)
    mgr.db = temp_db
    job = SimpleNamespace(job_id="job-2", job_type="basic", payload={}, name="n")

    await mgr._record_cron_run_fact(job, "completed", "x" * 500, datetime.now(UTC))

    rows = await temp_db.list_fact_events(kind="cron_run")
    assert len(rows) == 1
    assert rows[0].umo is None
    assert len(rows[0].reason) == 200
    assert rows[0].action == "completed"
