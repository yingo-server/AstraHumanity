"""Regression tests for QQ Official streaming buffer leading-character loss.

Production logs showed group streaming dropping the first delta:
  delta#1 head='不' buf='不'
  delta#2 head='稀' buf='稀'   # wrong, expected '不稀'

Root cause: send_buffer held a reference to the yielded MessageChain; upstream
reused/mutated that object. Fix: _append_stream_delta copies Plain text.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import botpy.message
import pytest

from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain
from astrbot.api.platform import (
    AstrBotMessage,
    MessageMember,
    MessageType,
    PlatformMetadata,
)
from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
    QQOfficialMessageEvent,
)


class _FakeClock:
    """Monotonic clock that advances only when the test asks it to."""

    def __init__(self, *, step: float = 0.0) -> None:
        self.now = 0.0
        self._step = step

    def time(self) -> float:
        value = self.now
        self.now += self._step
        return value


def _fake_loop(clock: _FakeClock):
    loop = SimpleNamespace()
    loop.time = clock.time
    return loop


def _extract_send_text(kwargs: dict) -> str:
    text = kwargs.get("content")
    if text:
        return str(text)
    md = kwargs.get("markdown")
    if isinstance(md, dict):
        return str(md.get("content") or "")
    if md is not None:
        return str(getattr(md, "content", None) or "")
    return ""


def _make_group_event() -> QQOfficialMessageEvent:
    raw = botpy.message.GroupMessage(
        api=None,
        event_id="event-1",
        data={
            "id": "msg-1",
            "author": {"member_openid": "member-1"},
            "group_openid": "group-1",
            "content": "ping",
            "timestamp": "0",
        },
    )
    abm = AstrBotMessage()
    abm.message_id = "msg-1"
    abm.session_id = "group-1"
    abm.group_id = "group-1"
    abm.self_id = "bot-1"
    abm.sender = MessageMember(user_id="member-1", nickname="u")
    abm.type = MessageType.GROUP_MESSAGE
    abm.message_str = "ping"
    abm.message = []
    abm.raw_message = raw
    meta = PlatformMetadata(name="qq_official", description="t", id="qq_official")
    bot = SimpleNamespace(api=SimpleNamespace(post_group_message=AsyncMock()))
    return QQOfficialMessageEvent(
        message_str="ping",
        message_obj=abm,
        platform_meta=meta,
        session_id="group-1",
        bot=bot,  # type: ignore[arg-type]
    )


def _make_c2c_event() -> QQOfficialMessageEvent:
    raw = botpy.message.C2CMessage(
        api=None,
        event_id="event-1",
        data={
            "id": "msg-1",
            "author": {"user_openid": "user-1"},
            "content": "ping",
            "timestamp": "0",
        },
    )
    abm = AstrBotMessage()
    abm.message_id = "msg-1"
    abm.session_id = "user-1"
    abm.self_id = "bot-1"
    abm.sender = MessageMember(user_id="user-1", nickname="u")
    abm.type = MessageType.FRIEND_MESSAGE
    abm.message_str = "ping"
    abm.message = []
    abm.raw_message = raw
    meta = PlatformMetadata(name="qq_official", description="t", id="qq_official")
    bot = SimpleNamespace(api=SimpleNamespace())
    return QQOfficialMessageEvent(
        message_str="ping",
        message_obj=abm,
        platform_meta=meta,
        session_id="user-1",
        bot=bot,  # type: ignore[arg-type]
    )


def test_append_stream_delta_copies_plain_and_survives_source_mutation() -> None:
    """Unit-level: owned buffer must not track later mutations of the delta."""
    event = _make_group_event()
    shared = MessageChain(chain=[Plain("不")])

    event._append_stream_delta(shared)
    shared.chain[0].text = "稀"  # mutate after append
    event._append_stream_delta(shared)
    shared.chain[0].text = "罕"
    event._append_stream_delta(shared)

    texts = [c.text for c in event._stream_buffer.chain if isinstance(c, Plain)]
    assert texts == ["不", "稀", "罕"]
    assert "".join(texts) == "不稀罕"


@pytest.mark.asyncio
async def test_group_stream_keeps_first_character_when_delta_reused() -> None:
    """End-to-end group send_streaming with reused/mutated MessageChain."""
    event = _make_group_event()
    captured: list[str] = []

    async def capture(**kwargs):
        captured.append(_extract_send_text(kwargs))
        return {"id": "out-1"}

    event.bot.api.post_group_message = AsyncMock(side_effect=capture)

    shared = MessageChain(chain=[Plain("不")])

    async def gen():
        shared.chain[0].text = "不"
        yield shared
        shared.chain[0].text = "稀"
        yield shared
        shared.chain[0].text = "罕？"
        yield shared

    clock = _FakeClock()
    event._stream_now = clock.time
    await event.send_streaming(gen())

    assert len(captured) == 1
    assert captured[0].startswith("不稀罕？")
    assert "不" in captured[0]


@pytest.mark.asyncio
async def test_group_stream_accumulates_independent_delta_chains() -> None:
    """Normal path: each yield is a fresh MessageChain (openai-style deltas)."""
    event = _make_group_event()
    captured: list[str] = []

    async def capture(**kwargs):
        captured.append(_extract_send_text(kwargs))
        return {"id": "out-1"}

    event.bot.api.post_group_message = AsyncMock(side_effect=capture)

    async def gen():
        yield MessageChain().message("不")
        yield MessageChain().message("稀")
        yield MessageChain().message("罕")
        yield MessageChain().message("？认识。")

    clock = _FakeClock()
    event._stream_now = clock.time
    await event.send_streaming(gen())

    assert len(captured) == 1
    assert captured[0].startswith("不稀罕？认识。")


@pytest.mark.asyncio
async def test_group_stream_preserves_empty_and_multi_char_deltas() -> None:
    event = _make_group_event()
    captured: list[str] = []

    async def capture(**kwargs):
        captured.append(_extract_send_text(kwargs))
        return {"id": "out-1"}

    event.bot.api.post_group_message = AsyncMock(side_effect=capture)

    async def gen():
        yield MessageChain().message("你好")
        yield MessageChain().message("\n\n")
        yield MessageChain().message("又来了？")

    clock = _FakeClock()
    event._stream_now = clock.time
    await event.send_streaming(gen())

    assert len(captured) == 1
    assert captured[0] == "你好\n\n又来了？"


@pytest.mark.asyncio
async def test_group_stream_keeps_non_plain_components() -> None:
    event = _make_group_event()
    captured_kwargs: list[dict] = []

    async def capture(**kwargs):
        captured_kwargs.append(kwargs)
        return {"id": "out-1"}

    event.bot.api.post_group_message = AsyncMock(side_effect=capture)

    async def gen():
        yield MessageChain().message("前")
        # Image may force media path; still ensure text buffer kept "前缀"
        yield MessageChain(chain=[Plain("缀")])

    clock = _FakeClock()
    event._stream_now = clock.time
    await event.send_streaming(gen())

    assert captured_kwargs
    text = _extract_send_text(captured_kwargs[0])
    assert text.startswith("前缀")


@pytest.mark.asyncio
async def test_c2c_stream_append_keeps_first_char_before_throttle_flush() -> None:
    """C2C also uses _append_stream_delta; keep time <1s so only final state=10 sends."""
    event = _make_c2c_event()
    sent_texts: list[str] = []

    async def fake_post_send(stream=None, **kwargs):
        # Capture buffer text at send time (before _post_send clears it).
        parts = []
        if event._stream_buffer:
            for c in event._stream_buffer.chain:
                if isinstance(c, Plain) and c.text:
                    parts.append(c.text)
        sent_texts.append("".join(parts))
        event._stream_buffer = None
        return {"id": f"stream-{len(sent_texts)}"}

    shared = MessageChain(chain=[Plain("不")])

    async def gen():
        shared.chain[0].text = "不"
        yield shared
        shared.chain[0].text = "稀"
        yield shared
        shared.chain[0].text = "罕"
        yield shared

    clock = _FakeClock()
    event._stream_now = clock.time
    with patch.object(event, "_post_send", side_effect=fake_post_send):
        await event.send_streaming(gen())

    # Only final state=10 flush with full accumulated text.
    assert len(sent_texts) == 1
    assert sent_texts[0] == "不稀罕"


@pytest.mark.asyncio
async def test_c2c_stream_closes_with_state10_when_tail_buffer_empty() -> None:
    """#10066: 中间分片把全文发完后生成器收尾时 buffer 为空，也必须补 state=10
    收尾帧，否则 QQ 超时把整段回滚到首包几个字。"""
    event = _make_c2c_event()
    frames: list[tuple[int | None, str]] = []

    async def fake_post_send(stream=None, **kwargs):
        parts = []
        if event._stream_buffer:
            for c in event._stream_buffer.chain:
                if isinstance(c, Plain) and c.text:
                    parts.append(c.text)
        frames.append((stream.get("state") if stream else None, "".join(parts)))
        event._stream_buffer = None
        return {"id": "stream-1"}

    async def gen():
        yield MessageChain().message("不")
        yield MessageChain().message("稀")
        # 之后没有新 delta：生成器以空 buffer 收尾

    clock = _FakeClock(step=1.5)
    event._stream_now = clock.time
    with patch.object(event, "_post_send", side_effect=fake_post_send):
        await event.send_streaming(gen())

    # 中间分片带走全文后，收尾帧仍要以 state=10 发出（最小 "\n" 收尾）
    assert (1, "不稀") in frames
    assert frames[-1] == (10, "\n")


@pytest.mark.asyncio
async def test_c2c_stream_break_closes_open_segment_with_empty_buffer() -> None:
    """#10066 同族：tool_call break 到达时 buffer 恰好为空但流已开，也要先补
    state=10 收尾再开新段，否则该段同样会被 QQ 超时回滚。"""
    event = _make_c2c_event()
    frames: list[tuple[int | None, str]] = []

    async def fake_post_send(stream=None, **kwargs):
        parts = []
        if event._stream_buffer:
            for c in event._stream_buffer.chain:
                if isinstance(c, Plain) and c.text:
                    parts.append(c.text)
        frames.append((stream.get("state") if stream else None, "".join(parts)))
        event._stream_buffer = None
        return {"id": "stream-1"}

    async def gen():
        yield MessageChain().message("首段文本")
        yield MessageChain(type="break")

    clock = _FakeClock(step=1.5)
    clock.now = 2.0
    event._stream_now = clock.time
    with patch.object(event, "_post_send", side_effect=fake_post_send):
        await event.send_streaming(gen())

    assert frames[0] == (1, "首段文本")
    assert frames[1] == (10, "\n")
    # break 后 buffer 空且新段未开：结尾不再多发收尾帧
    assert len(frames) == 2


@pytest.mark.asyncio
async def test_group_stream_sends_once_after_all_deltas() -> None:
    event = _make_group_event()
    calls = 0

    async def capture(**kwargs):
        nonlocal calls
        calls += 1
        return {"id": f"out-{calls}"}

    event.bot.api.post_group_message = AsyncMock(side_effect=capture)

    async def gen():
        for ch in "不稀罕":
            yield MessageChain().message(ch)

    clock = _FakeClock()
    event._stream_now = clock.time
    await event.send_streaming(gen())
    assert calls == 1


@pytest.mark.asyncio
async def test_c2c_stream_closes_when_tail_is_empty_plain() -> None:
    """#10069 review: 结尾只剩空 Plain("") 的 buffer 也被视为空，照样补
    state=10 收尾帧；否则 _post_send_one 拒掉空文本，流照样被超时回滚。"""
    event = _make_c2c_event()
    frames: list[tuple[int | None, str]] = []

    async def fake_post_send(stream=None, **kwargs):
        parts = []
        if event._stream_buffer:
            for c in event._stream_buffer.chain:
                if isinstance(c, Plain) and c.text:
                    parts.append(c.text)
        frames.append((stream.get("state") if stream else None, "".join(parts)))
        event._stream_buffer = None
        return {"id": "stream-1"}

    async def gen():
        yield MessageChain().message("不")
        yield MessageChain().message("稀")
        yield MessageChain(chain=[Plain("")])  # 空 delta 收尾

    clock = _FakeClock(step=1.5)
    event._stream_now = clock.time
    with patch.object(event, "_post_send", side_effect=fake_post_send):
        await event.send_streaming(gen())

    # 中间分片带走全文，空 Plain 尾也照样补 state=10 最小收尾帧
    assert frames[0] == (1, "不稀")
    assert frames[-1] == (10, "\n")


@pytest.mark.asyncio
async def test_c2c_stream_media_tail_still_sends_closing_state10() -> None:
    """Media cannot travel inside a stream frame, but state=10 must still be sent."""
    from astrbot.api.message_components import Image

    event = _make_c2c_event()
    sent: list[tuple[int | None, str, bool]] = []

    async def fake_post_send_one(chain, stream=None):
        text = "".join(c.text for c in chain.chain if isinstance(c, Plain))
        has_media = any(isinstance(c, Image) for c in chain.chain)
        sent.append((stream.get("state") if stream else None, text, has_media))
        return {"id": "stream-1"}

    async def gen():
        yield MessageChain().message("hello")
        yield MessageChain(chain=[Image(file="x.png")])

    # Advance the clock so the first delta opens the stream (id assigned) and
    # the media tail lands in the unsent buffer without a second throttle flush.
    clock = _FakeClock(step=0.0)
    clock.now = 1.5
    event._stream_now = clock.time
    with patch.object(event, "_post_send_one", side_effect=fake_post_send_one):
        await event.send_streaming(gen())

    assert sent[0] == (1, "hello", False)
    assert sent[1] == (None, "", True)
    assert sent[-1] == (10, "\n", False)


@pytest.mark.asyncio
async def test_plugin_send_during_stream_keeps_accumulated_buffer() -> None:
    """A plugin calling event.send() mid-stream must not wipe stream deltas."""
    event = _make_c2c_event()
    sent: list[str] = []

    async def fake_post_send_one(chain, stream=None):
        text = "".join(c.text for c in chain.chain if isinstance(c, Plain))
        sent.append(text)
        return {"id": "stream-1"}

    async def gen():
        yield MessageChain().message("前半")
        await event.send(MessageChain().message("插件消息"))
        yield MessageChain().message("后半")

    event._stream_now = _FakeClock().time
    with patch.object(event, "_post_send_one", side_effect=fake_post_send_one):
        await event.send_streaming(gen())

    assert "插件消息" in sent
    assert "前半后半" in sent
