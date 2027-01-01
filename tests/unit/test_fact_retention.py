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


class _RecordingResult:
    rowcount = 1


class _RecordingSession:
    """Capture the statement handed to ``session.execute``."""

    def __init__(self, statements: list):
        self._statements = statements

    async def execute(self, statement, *args, **kwargs):
        self._statements.append(statement)
        return _RecordingResult()

    async def commit(self) -> None:
        return None


class _RecordingDb:
    """Minimal ``get_db()`` async-context-manager stand-in."""

    def __init__(self, session):
        self._session = session

    def get_db(self):
        session = self._session

        class _Ctx:
            async def __aenter__(self):
                return session

            async def __aexit__(self, *exc_info):
                return False

        return _Ctx()


@pytest.mark.asyncio
async def test_cleanup_deletes_through_orm_with_strict_less_than(monkeypatch):
    """The prune is an ORM delete on ``FactEvent`` with ``ts < cutoff``."""
    from sqlalchemy.dialects import sqlite as sqlite_dialect

    _freeze_now(monkeypatch)
    cutoff = FIXED_NOW - timedelta(days=30)
    statements: list = []
    db = _RecordingDb(_RecordingSession(statements))

    deleted = await cleanup_old_facts(db, 30)

    assert deleted == 1
    assert len(statements) == 1
    statement = statements[0]
    # ORM DELETE against the FactEvent model, not a raw text() statement.
    assert type(statement).__name__ == "Delete"
    compiled = statement.compile(dialect=sqlite_dialect.dialect())
    sql = str(compiled)
    assert "DELETE FROM fact_events" in sql
    assert "fact_events.ts <" in sql
    assert "fact_events.ts <=" not in sql
    # The single bound parameter is the strictly-before cutoff.
    (bound,) = compiled.params.values()
    assert bound == cutoff
