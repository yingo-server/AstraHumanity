"""GroupTranscript: one read model for recent group messages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrbot.core.group_transcript import GroupTranscript

UMO = "aiocqhttp:GroupMessage:g1"


def _row(row_id: int, text: str, minutes_ago: float | None = 0):
    created = None
    if minutes_ago is not None:
        created = datetime.now(UTC).replace(tzinfo=None) - timedelta(
            minutes=minutes_ago
        )
    return SimpleNamespace(
        id=row_id,
        sender_id="1",
        sender_name="张三",
        content={"type": "user", "message": [{"type": "plain", "text": text}]},
        created_at=created,
    )


def _manager(rows, calls=None, exc=None):
    async def get(platform_id=None, user_id=None, page=1, page_size=200):
        if calls is not None:
            calls.append(
                {"platform_id": platform_id, "user_id": user_id, "page_size": page_size}
            )
        if exc is not None:
            raise exc
        return list(rows)

    return SimpleNamespace(get=get)


@pytest.mark.asyncio
async def test_recent_asks_the_store_for_the_right_scope():
    calls: list = []
    rows = [_row(1, "a"), _row(2, "b"), _row(3, "c")]
    transcript = GroupTranscript(_manager(rows, calls))

    got = await transcript.recent(UMO, limit=2)

    assert [r.id for r in got] == [2, 3]  # oldest-first, last N kept
    assert calls == [{"platform_id": "aiocqhttp", "user_id": UMO, "page_size": 2}]


@pytest.mark.asyncio
async def test_recent_caps_page_size_and_tolerates_bad_limit():
    calls: list = []
    transcript = GroupTranscript(_manager([_row(1, "a")], calls))

    await transcript.recent(UMO, limit=999)
    await transcript.recent(UMO, limit=0)
    await transcript.recent(UMO, limit="oops")

    assert calls[0]["page_size"] == 200
    assert calls[1]["page_size"] == 1
    assert calls[2]["page_size"] == 1


@pytest.mark.asyncio
async def test_recent_without_manager_or_umo():
    assert await GroupTranscript(None).recent(UMO, limit=5) == []
    assert not GroupTranscript(None).available
    assert await GroupTranscript(_manager([_row(1, "a")])).recent("", limit=5) == []


@pytest.mark.asyncio
async def test_recent_propagates_store_errors():
    transcript = GroupTranscript(_manager([], exc=RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        await transcript.recent(UMO, limit=3)


@pytest.mark.asyncio
async def test_window_keeps_only_rows_inside_the_time_span():
    rows = [
        _row(1, "old", minutes_ago=30),
        _row(2, "recent", minutes_ago=3),
        _row(3, "now", minutes_ago=0),
    ]
    transcript = GroupTranscript(_manager(rows))

    got = await transcript.window(UMO, minutes=10, limit=10)

    assert [r.id for r in got] == [2, 3]


@pytest.mark.asyncio
async def test_window_drops_rows_without_usable_timestamp():
    rows = [_row(1, "no-stamp", minutes_ago=None), _row(2, "now", minutes_ago=0)]
    transcript = GroupTranscript(_manager(rows))

    got = await transcript.window(UMO, minutes=10, limit=10)

    assert [r.id for r in got] == [2]


@pytest.mark.asyncio
async def test_window_handles_aware_timestamps():
    aware = SimpleNamespace(
        id=1,
        sender_name="x",
        content={"type": "user", "message": [{"type": "plain", "text": "hi"}]},
        created_at=datetime.now(UTC) - timedelta(minutes=2),
    )
    transcript = GroupTranscript(_manager([aware]))
    assert [r.id for r in await transcript.window(UMO, minutes=10, limit=10)] == [1]


def test_lines_render_rows_with_the_canonical_formatter():
    rows = [_row(7, "看图")]
    lines = GroupTranscript.lines(rows)
    assert len(lines) == 1
    assert lines[0].startswith("#7 ")
    assert "看图" in lines[0]


@pytest.mark.asyncio
async def test_group_chat_context_returns_empty_when_store_fails():
    from unittest.mock import MagicMock

    from astrbot.builtin_stars.astrbot.group_chat_context import GroupChatContext

    context = MagicMock()
    context.message_history_manager = _manager([], exc=RuntimeError("db down"))
    gcc = GroupChatContext(MagicMock(), context)

    assert await gcc._fetch_recent_history(UMO, 5) == []
