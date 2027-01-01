"""Schema tests for the indexes that back the dashboard overview polling.

The overview runs several aggregates per poll (default 30s).  The fact ledger
(``ix_fact_events_kind_ts``), ``chat_request_stats.created_at`` and the
``platform_stats`` / ``reply_guard_stats`` unique constraints already lead with
the filtered column; the legacy ``provider_stats`` rows did not, so the
``chat_usage`` union arm fell back to scanning every ``agent_type='internal'``
row for the ``created_at`` window.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from astrbot.core.db.sqlite import SQLiteDatabase

INDEX_NAME = "ix_provider_stats_agent_type_created_at"


def _indexes(db_path: str, table: str) -> dict[str, str]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=?",
            (table,),
        ).fetchall()
    finally:
        conn.close()
    return {name: sql or "" for name, sql in rows}


def _query_plan(db_path: str, sql: str) -> str:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
    finally:
        conn.close()
    return "\n".join(str(row[-1]) for row in rows)


@pytest.mark.asyncio
async def test_fresh_database_indexes_provider_stats_window(tmp_path: Path) -> None:
    db_path = str(tmp_path / "overview.db")
    db = SQLiteDatabase(db_path)
    await db.initialize()
    await db.engine.dispose()

    indexes = _indexes(db_path, "provider_stats")
    assert INDEX_NAME in indexes
    assert "(agent_type, created_at)" in indexes[INDEX_NAME]


@pytest.mark.asyncio
async def test_migration_adds_index_to_existing_database(tmp_path: Path) -> None:
    """Existing installs get the index from _initialize_schema, not create_all."""
    db_path = str(tmp_path / "legacy.db")
    db = SQLiteDatabase(db_path)
    await db.initialize()
    await db.engine.dispose()

    conn = sqlite3.connect(db_path)
    conn.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
    conn.commit()
    conn.close()
    assert INDEX_NAME not in _indexes(db_path, "provider_stats")

    reopened = SQLiteDatabase(db_path)
    await reopened.initialize()
    await reopened.engine.dispose()

    assert INDEX_NAME in _indexes(db_path, "provider_stats")


@pytest.mark.asyncio
async def test_provider_stats_window_uses_composite_index(tmp_path: Path) -> None:
    db_path = str(tmp_path / "plan.db")
    db = SQLiteDatabase(db_path)
    await db.initialize()
    await db.engine.dispose()

    plan = _query_plan(
        db_path,
        "SELECT created_at FROM provider_stats "
        "WHERE agent_type = 'internal' "
        "AND created_at >= '2026-01-01 00:00:00' "
        "AND created_at < '2026-01-02 00:00:00'",
    )

    assert INDEX_NAME in plan
