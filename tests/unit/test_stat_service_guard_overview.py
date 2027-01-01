"""Overview reply-guard aggregation: fact ledger first, derived counter as fallback."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

from astrbot.dashboard.services.stat_service import StatService


def _service(db) -> StatService:
    return StatService(db_helper=db, core_lifecycle=MagicMock(), config={})


def _ago(delta: timedelta) -> datetime:
    return datetime.now(UTC).replace(tzinfo=None) - delta


async def _fact(
    db, *, action, reason=None, platform_id="aiocqhttp", delta=timedelta(0)
):
    await db.insert_fact_event(
        kind="reply_guard",
        ts=_ago(delta),
        action=action,
        reason=reason,
        platform_id=platform_id,
    )


@pytest.mark.asyncio
async def test_guard_overview_reads_fact_ledger(temp_db):
    await _fact(temp_db, action="collapse", reason="dup_removed", platform_id="p1")
    await _fact(temp_db, action="pass", reason="echo", platform_id="p1")
    await _fact(temp_db, action="pass", reason=None, platform_id="p2")
    await _fact(temp_db, action="drop", reason="echo", platform_id="p2")

    guard = (await _service(temp_db).get_usage_overview("24h"))["reply_guard"]

    assert guard["total"] == 4
    assert guard["dup_removed"] == 1
    assert guard["echo"] == 2
    assert guard["empty"] == 0
    assert guard["dropped"] == 1
    assert guard["source"] == "facts"
    assert guard["by_platform"][0]["total"] == 2


@pytest.mark.asyncio
async def test_guard_overview_counts_empty_reason(temp_db):
    await _fact(temp_db, action="drop", reason="empty", platform_id="p1")

    guard = (await _service(temp_db).get_usage_overview("24h"))["reply_guard"]

    assert guard["total"] == 1
    assert guard["empty"] == 1
    assert guard["dropped"] == 1
    assert guard["dup_removed"] == 0


@pytest.mark.asyncio
async def test_guard_overview_ignores_other_kinds_and_old_rows(temp_db):
    await temp_db.insert_fact_event(
        kind="gateway_inbound", ts=_ago(timedelta(0)), action="accept"
    )
    await _fact(
        temp_db, action="collapse", reason="dup_removed", delta=timedelta(days=2)
    )
    svc = _service(temp_db)

    day = (await svc.get_usage_overview("24h"))["reply_guard"]
    week = (await svc.get_usage_overview("7d"))["reply_guard"]

    assert day["total"] == 0
    assert week["total"] == 1
    assert week["dup_removed"] == 1


@pytest.mark.asyncio
async def test_guard_overview_falls_back_to_counter_table(temp_db):
    async with temp_db.get_db() as session:
        await session.execute(
            text(
                "INSERT INTO reply_guard_stats "
                "(timestamp, platform_id, total, dup_removed, echo, empty) "
                "VALUES (:ts, 'p1', 5, 2, 3, 1)"
            ),
            {"ts": _ago(timedelta(minutes=30))},
        )
        await session.commit()

    guard = (await _service(temp_db).get_usage_overview("24h"))["reply_guard"]

    assert guard["source"] == "counter"
    assert guard["total"] == 5
    assert guard["dup_removed"] == 2
    assert guard["echo"] == 3
    assert guard["empty"] == 1
    assert guard["dropped"] == 0
    assert guard["by_platform"] == []


@pytest.mark.asyncio
async def test_guard_overview_empty_database_yields_zeroes(temp_db):
    guard = (await _service(temp_db).get_usage_overview("24h"))["reply_guard"]

    assert guard == {
        "total": 0,
        "dup_removed": 0,
        "echo": 0,
        "empty": 0,
        "dropped": 0,
        "source": "counter",
        "by_platform": [],
    }


@pytest.mark.asyncio
async def test_guard_overview_by_platform_ranks_and_caps_at_ten(temp_db):
    for index in range(12):
        await _fact(temp_db, action="pass", platform_id=f"p{index:02d}")
    # Platform with the most rows must rank first.
    await _fact(temp_db, action="drop", reason="empty", platform_id="p11")

    guard = (await _service(temp_db).get_usage_overview("24h"))["reply_guard"]

    assert len(guard["by_platform"]) == 10
    assert guard["by_platform"][0] == {"platform_id": "p11", "total": 2, "dropped": 1}
    totals = [row["total"] for row in guard["by_platform"]]
    assert totals == sorted(totals, reverse=True)


@pytest.mark.asyncio
async def test_guard_overview_unknown_platform_bucket(temp_db):
    await temp_db.insert_fact_event(kind="reply_guard", action="pass", platform_id=None)

    guard = (await _service(temp_db).get_usage_overview("24h"))["reply_guard"]

    assert guard["by_platform"] == [
        {"platform_id": "unknown", "total": 1, "dropped": 0}
    ]


@pytest.mark.asyncio
async def test_overview_invalid_range_falls_back_to_24h(temp_db):
    data = await _service(temp_db).get_usage_overview("bogus")
    assert data["range"] == "24h"
    assert len(data["trend"]) == 24


@pytest.mark.asyncio
async def test_overview_trend_zero_filled_for_7d(temp_db):
    data = await _service(temp_db).get_usage_overview("7d")
    assert data["range"] == "7d"
    labels = [bucket["bucket"] for bucket in data["trend"]]
    # Covers the 7-day window plus its partial edge day.
    assert len(labels) in (7, 8)
    assert labels == sorted(labels)
    assert all(bucket["attempts"] == 0 for bucket in data["trend"])
