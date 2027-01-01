"""Overview aggregation tests: requests / tokens / latency / providers / trend."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from astrbot.core.db.po import ChatRequestStat
from astrbot.dashboard.services import stat_service
from astrbot.dashboard.services.stat_service import StatService, StatServiceError


def _service(db) -> StatService:
    return StatService(db_helper=db, core_lifecycle=MagicMock(), config={})


def _ago(delta: timedelta) -> datetime:
    return datetime.now(UTC).replace(tzinfo=None) - delta


async def _add(db, **kwargs):
    defaults = {
        "created_at": _ago(timedelta(minutes=5)),
        "provider_id": "openai",
        "provider_model": "gpt-x",
        "umo": "aiocqhttp:GroupMessage:g1",
        "status": "completed",
        "token_input_other": 0,
        "token_input_cached": 0,
        "token_output": 0,
        "duration": 0.0,
        "time_to_first_token": 0.0,
    }
    defaults.update(kwargs)
    async with db.get_db() as session:
        session.add(ChatRequestStat(**defaults))
        await session.commit()


@pytest.mark.asyncio
async def test_overview_aggregates_requests_tokens_latency_sessions(temp_db):
    await _add(
        temp_db,
        umo="aiocqhttp:GroupMessage:g1",
        token_input_other=10,
        token_input_cached=5,
        token_output=7,
        duration=2.0,
        time_to_first_token=0.5,
    )
    await _add(
        temp_db,
        umo="aiocqhttp:GroupMessage:g2",
        status="failed",
        token_input_other=1,
        duration=4.0,
        time_to_first_token=0.0,
    )
    await _add(
        temp_db,
        provider_id="anthropic",
        provider_model="claude",
        umo="",
        token_input_other=20,
        token_output=3,
        duration=0.0,
        time_to_first_token=None,
    )
    await temp_db.insert_platform_stats("aiocqhttp", "aiocqhttp", 4, datetime.now())

    data = await _service(temp_db).get_usage_overview("24h")

    assert data["range"] == "24h"
    assert data["requests"] == {
        "attempts": 3,
        "completed": 2,
        "failed": 1,
        "success_rate": 0.6667,
    }
    assert data["tokens"] == {
        "total": 46,
        "input": 36,
        "cached_input": 5,
        "output": 10,
        "cache_hit_rate": 0.1389,
    }
    assert data["latency"] == {"avg_duration_ms": 3000.0, "avg_ttft_ms": 500.0}
    assert data["sessions"] == {"active": 2, "messages": 4}


@pytest.mark.asyncio
async def test_overview_empty_database_is_zeroed(temp_db):
    data = await _service(temp_db).get_usage_overview("24h")

    assert data["requests"] == {
        "attempts": 0,
        "completed": 0,
        "failed": 0,
        "success_rate": 0.0,
    }
    assert data["tokens"]["total"] == 0
    assert data["tokens"]["cache_hit_rate"] == 0.0
    assert data["latency"] == {"avg_duration_ms": 0.0, "avg_ttft_ms": 0.0}
    assert data["sessions"] == {"active": 0, "messages": 0}
    assert data["statuses"] == []
    assert data["by_provider"] == []
    assert data["by_model"] == []
    assert len(data["trend"]) == 24


@pytest.mark.asyncio
async def test_overview_groups_providers_and_models(temp_db):
    for _ in range(3):
        await _add(
            temp_db, provider_id="openai", provider_model="gpt-x", token_output=1
        )
    await _add(
        temp_db, provider_id="anthropic", provider_model="claude", token_output=5
    )
    await _add(
        temp_db,
        provider_id="anthropic",
        provider_model="claude",
        status="failed",
    )

    data = await _service(temp_db).get_usage_overview("24h")

    assert data["by_provider"] == [
        {"provider_id": "openai", "calls": 3, "tokens": 3},
        {"provider_id": "anthropic", "calls": 2, "tokens": 5},
    ]
    assert data["by_model"] == [
        {"provider_id": "openai", "model": "gpt-x", "calls": 3, "tokens": 3},
        {"provider_id": "anthropic", "model": "claude", "calls": 2, "tokens": 5},
    ]
    assert data["statuses"] == [
        {"status": "completed", "count": 4},
        {"status": "failed", "count": 1},
    ]


@pytest.mark.asyncio
async def test_overview_ranks_cap_at_ten(temp_db):
    for index in range(12):
        await _add(temp_db, provider_id=f"p{index:02d}", provider_model="m")

    data = await _service(temp_db).get_usage_overview("24h")

    assert len(data["by_provider"]) == 10
    assert len(data["by_model"]) == 10


@pytest.mark.asyncio
async def test_overview_excludes_rows_outside_the_window(temp_db):
    await _add(temp_db, created_at=_ago(timedelta(hours=30)), provider_id="old")
    await _add(temp_db, created_at=_ago(timedelta(days=30)), provider_id="older")
    await _add(temp_db, provider_id="fresh")

    svc = _service(temp_db)
    day = await svc.get_usage_overview("24h")
    week = await svc.get_usage_overview("7d")

    assert [row["provider_id"] for row in day["by_provider"]] == ["fresh"]
    assert {row["provider_id"] for row in week["by_provider"]} == {"fresh", "old"}
    assert day["requests"]["attempts"] == 1
    assert week["requests"]["attempts"] == 2


@pytest.mark.asyncio
async def test_overview_trend_carries_attempts_and_tokens(temp_db):
    await _add(temp_db, token_input_other=15, token_output=5)
    await _add(temp_db, status="failed", token_input_other=10)

    data = await _service(temp_db).get_usage_overview("24h")

    assert sum(bucket["attempts"] for bucket in data["trend"]) == 2
    assert sum(bucket["tokens"] for bucket in data["trend"]) == 30
    assert sum(bucket["failed"] for bucket in data["trend"]) == 1
    # The rows land in the bucket of their own timestamp; asserting on the
    # *last* bucket made this test fail in the first minutes of every hour.
    assert max(bucket["attempts"] for bucket in data["trend"]) >= 1


@pytest.mark.asyncio
async def test_overview_latency_ignores_non_positive_samples(temp_db):
    await _add(temp_db, duration=1.0, time_to_first_token=0.2)
    await _add(temp_db, duration=3.0, time_to_first_token=0.0)
    await _add(temp_db, duration=5.0, time_to_first_token=0.4)

    data = await _service(temp_db).get_usage_overview("24h")

    # Avg duration: (1 + 3 + 5) / 3 = 3s. Avg TTFT ignores the zero sample.
    assert data["latency"] == {"avg_duration_ms": 3000.0, "avg_ttft_ms": 300.0}


class _ExplodingSession:
    """Session stub whose every query fails, like a locked or corrupt database."""

    async def execute(self, *_args, **_kwargs):
        raise RuntimeError("database is locked")


class _BrokenConnectDb:
    """Database stub that raises while opening a session."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def get_db(self):
        self.calls += 1
        raise self.error


class _BrokenQueryDb:
    """Database stub that opens a session whose queries all fail."""

    @asynccontextmanager
    async def get_db(self):
        yield _ExplodingSession()


@pytest.mark.asyncio
async def test_overview_wraps_connection_failures_in_stat_service_error(monkeypatch):
    """A database that cannot open a session is reported as StatServiceError."""
    errors: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(
        stat_service.logger,
        "error",
        lambda *args, **kwargs: errors.append((args, kwargs)),
    )
    db = _BrokenConnectDb(RuntimeError("unable to open database file"))

    with pytest.raises(StatServiceError) as excinfo:
        await StatService(
            db_helper=db, core_lifecycle=MagicMock(), config={}
        ).get_usage_overview("24h")

    assert str(excinfo.value) == "获取概览统计失败，请查看后端日志。"
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    # The traceback is logged before the error is translated for the route.
    assert len(errors) == 1
    assert errors[0][1]["exc_info"] is True


@pytest.mark.asyncio
async def test_overview_wraps_query_failures_in_stat_service_error():
    """A failing aggregate query never escapes as a raw database exception."""
    with pytest.raises(StatServiceError) as excinfo:
        await StatService(
            db_helper=_BrokenQueryDb(), core_lifecycle=MagicMock(), config={}
        ).get_usage_overview("7d")

    assert str(excinfo.value) == "获取概览统计失败，请查看后端日志。"
    cause = excinfo.value.__cause__
    assert isinstance(cause, RuntimeError)
    assert "database is locked" in str(cause)
