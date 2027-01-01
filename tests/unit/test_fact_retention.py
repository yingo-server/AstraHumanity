"""Retention tests for the fact ledger (``fact_events`` pruning)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from astrbot.core import fact_ledger
from astrbot.core.fact_ledger import (
    FACT_GATEWAY_INBOUND,
    cleanup_old_facts,
)

FIXED_NOW = datetime(2026, 1, 1, 12, 0, 0)


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _freeze_now(monkeypatch: pytest.MonkeyPatch, now: datetime = FIXED_NOW) -> None:
    """Pin the clock used by ``cleanup_old_facts`` for boundary assertions."""
    monkeypatch.setattr(fact_ledger, "utc_now_naive", lambda: now)


async def _insert(db, ts: datetime, *, action: str = "seed") -> int | None:
    return await db.insert_fact_event(
        kind=FACT_GATEWAY_INBOUND,
        ts=ts,
        umo="aiocqhttp:GroupMessage:g1",
        platform_id="aiocqhttp",
        session_id="g1",
        message_type="GroupMessage",
        action=action,
        trust="member",
    )


@pytest.mark.asyncio
async def test_cleanup_deletes_old_facts_and_keeps_new(temp_db, monkeypatch):
    now = _utc_now_naive()
    _freeze_now(monkeypatch, now)
    old_a = await _insert(temp_db, now - timedelta(days=40), action="old-a")
    old_b = await _insert(temp_db, now - timedelta(days=31), action="old-b")
    fresh = await _insert(temp_db, now - timedelta(days=1), action="fresh")
    assert all(isinstance(row_id, int) for row_id in (old_a, old_b, fresh))

    deleted = await cleanup_old_facts(temp_db, 30)

    assert deleted == 2
    rows = await temp_db.list_fact_events(limit=50)
    remaining = {row.action for row in rows}
    assert remaining == {"fresh"}
    assert [row.id for row in rows] == [fresh]


@pytest.mark.asyncio
async def test_cleanup_returns_zero_when_nothing_is_old(temp_db, monkeypatch):
    now = _utc_now_naive()
    _freeze_now(monkeypatch, now)
    await _insert(temp_db, now - timedelta(days=2))

    assert await cleanup_old_facts(temp_db, 30) == 0
    assert len(await temp_db.list_fact_events(limit=50)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [0, -1, -365])
async def test_disabled_retention_deletes_nothing(temp_db, days):
    now = _utc_now_naive()
    await _insert(temp_db, now - timedelta(days=4000), action="ancient")

    assert await cleanup_old_facts(temp_db, days) == 0
    rows = await temp_db.list_fact_events(limit=10)
    assert [row.action for row in rows] == ["ancient"]


@pytest.mark.asyncio
async def test_disabled_retention_does_not_touch_database():
    class _ExplodingDb:
        def get_db(self):  # pragma: no cover - must never be awaited
            raise AssertionError("disabled retention must not open a session")

    assert await cleanup_old_facts(_ExplodingDb(), 0) == 0
    assert await cleanup_old_facts(_ExplodingDb(), -5) == 0


@pytest.mark.asyncio
async def test_cleanup_boundary_is_strictly_before_cutoff(temp_db, monkeypatch):
    _freeze_now(monkeypatch)
    cutoff = FIXED_NOW - timedelta(days=30)

    await _insert(temp_db, cutoff - timedelta(seconds=1), action="just-old")
    await _insert(temp_db, cutoff, action="on-boundary")
    await _insert(temp_db, cutoff + timedelta(seconds=1), action="just-new")

    deleted = await cleanup_old_facts(temp_db, 30)

    # ``ts < cutoff``: only the row strictly older than the cutoff is removed.
    assert deleted == 1
    remaining = {row.action for row in await temp_db.list_fact_events(limit=50)}
    assert remaining == {"on-boundary", "just-new"}


@pytest.mark.asyncio
async def test_cleanup_with_none_db_helper_returns_zero():
    assert await cleanup_old_facts(None, 30) == 0


@pytest.mark.asyncio
async def test_cleanup_never_raises_on_database_error():
    class _BrokenDb:
        def get_db(self):
            raise RuntimeError("db is gone")

    assert await cleanup_old_facts(_BrokenDb(), 30) == 0
