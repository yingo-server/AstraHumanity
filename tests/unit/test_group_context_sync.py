import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from astrbot.api.platform import MessageType
from astrbot.api.provider import ProviderRequest
from astrbot.builtin_stars.astrbot.group_chat_context import GroupChatContext
from astrbot.core.config.default import DEFAULT_CONFIG


def _row(row_id: int, text: str, role: str = "user", sender: str = "张三"):
    return SimpleNamespace(
        id=row_id,
        sender_id="1001",
        sender_name=sender,
        content={"type": role, "message": [{"type": "plain", "text": text}]},
        created_at=datetime(2026, 1, 1, 12, 0, row_id % 60),
    )


def _make_gcc(*, rows=None, overrides=None):
    ltm = dict(DEFAULT_CONFIG["provider_ltm_settings"])
    if overrides:
        ltm.update(overrides)
    context = MagicMock()
    context.get_config.return_value = {"provider_ltm_settings": ltm}
    history = MagicMock()

    async def _get(platform_id=None, user_id=None, page=1, page_size=200):
        return list(rows or [])[-page_size:]

    history.get = AsyncMock(side_effect=_get)
    context.message_history_manager = history
    gcc = GroupChatContext(MagicMock(), context)
    return gcc, context, history


def _make_event(umo: str = "aiocqhttp:GroupMessage:g1"):
    store: dict[str, object] = {}
    event = MagicMock()
    event.unified_msg_origin = umo
    event.get_message_type.return_value = MessageType.GROUP_MESSAGE
    event.get_extra.side_effect = lambda key, default=None: store.get(key, default)
    event.set_extra.side_effect = store.__setitem__
    return event, store


@pytest.mark.asyncio
async def test_hot_sync_injects_recent_messages_as_temp_parts():
    rows = [_row(1, "第一条"), _row(2, "第二条", role="bot", sender="机器人")]
    gcc, _, history = _make_gcc(rows=rows, overrides={"group_sync_cold_enable": False})
    event, _ = _make_event()
    req = ProviderRequest(prompt="hi")

    await gcc._inject_sync_blocks(event, req)

    # Scene mode: the recent messages become turns of the same window.
    assert req.extra_user_content_parts == []
    assert [turn["role"] for turn in req.contexts] == ["user", "assistant"]
    assert "第一条" in req.contexts[0]["content"]
    assert "张三" in req.contexts[0]["content"]
    assert req.contexts[1]["content"] == "第二条"
    assert all(turn["_no_save"] is True for turn in req.contexts)
    assert history.get.await_count >= 1
    # Idempotent for the same request object.
    count = len(req.contexts)
    await gcc._inject_sync_blocks(event, req)
    assert len(req.contexts) == count


@pytest.mark.asyncio
async def test_hot_sync_skipped_within_two_minute_continuity_window():
    gcc, _, history = _make_gcc(
        rows=[_row(1, "x")], overrides={"group_sync_cold_enable": False}
    )
    event, _ = _make_event()
    umo = event.unified_msg_origin
    gcc._sync_state[umo]["last_cold_at"] = time.monotonic()
    gcc._sync_state[umo]["cold_pending"] = False
    gcc._sync_state[umo]["last_msg_at"] = time.monotonic()
    gcc._sync_state[umo]["last_gap"] = 30  # continuous conversation
    req = ProviderRequest(prompt="hi")

    await gcc._inject_sync_blocks(event, req)

    assert req.extra_user_content_parts == []
    assert req.contexts == []
    history.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_cold_sync_snapshot_injected_once_and_cleared_session():
    rows = [_row(i, f"m{i}") for i in range(1, 61)]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_hot_enable": False})
    event, _ = _make_event()
    umo = event.unified_msg_origin

    assert await gcc.run_cold_sync(umo) is True
    block = gcc._sync_state[umo]["cold_block"]
    assert "COLD SYNC" in block
    assert "#60 " in block and "#11 " in block
    assert "#10 " not in block  # only the most recent 50 rows

    req = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req)
    # 50 consecutive member messages collapse into one alternating ``user`` turn.
    assert len(req.contexts) == 1
    assert all(turn["_no_save"] is True for turn in req.contexts)
    assert "m60" in req.contexts[-1]["content"]
    assert "m11" in req.contexts[0]["content"]
    assert "m10" not in req.contexts[0]["content"]
    assert "\n" in req.contexts[0]["content"]
    assert gcc._sync_state[umo]["cold_pending"] is False

    # A second request must not re-inject the same snapshot.
    req2 = ProviderRequest(prompt="hi2")
    await gcc._inject_sync_blocks(event, req2)
    assert req2.contexts == []

    gcc.clear_session(umo)
    assert umo not in gcc._sync_state


@pytest.mark.asyncio
async def test_sync_disabled_injects_nothing():
    gcc, _, history = _make_gcc(
        rows=[_row(1, "x")], overrides={"group_sync_enable": False}
    )
    event, _ = _make_event()
    req = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req)
    assert req.extra_user_content_parts == []
    assert req.contexts == []
    assert not await gcc.run_cold_sync(event.unified_msg_origin)
    history.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_state_is_isolated_per_umo():
    gcc, _, history = _make_gcc(rows=[_row(1, "x")])
    event_a, _ = _make_event("aiocqhttp:GroupMessage:group_a")
    event_b, _ = _make_event("aiocqhttp:GroupMessage:group_b")

    await gcc.run_cold_sync(event_a.unified_msg_origin)
    assert gcc._sync_state[event_a.unified_msg_origin].get("cold_block")
    assert not gcc._sync_state[event_b.unified_msg_origin].get("cold_block")

    req_b = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event_b, req_b)
    texts_b = [str(turn.get("content", "")) for turn in req_b.contexts]
    assert not any("group_a" in t for t in texts_b)
    assert history.get.await_args.kwargs["user_id"] == event_b.unified_msg_origin


def test_render_history_row_handles_media_placeholders():
    row = SimpleNamespace(
        id=7,
        sender_id="1",
        sender_name="李四",
        content={
            "type": "user",
            "message": [
                {"type": "plain", "text": "看图"},
                {"type": "image"},
                {"type": "at", "name": "bot"},
            ],
        },
        created_at=datetime(2026, 1, 1, 9, 8, 7),
    )
    from astrbot.builtin_stars.astrbot.group_chat_context import _render_history_row

    line = _render_history_row(row)
    assert line.startswith("#7 ")
    assert "[Image]" in line and "@bot" in line and "看图" in line


@pytest.mark.asyncio
async def test_hot_sync_only_injects_new_rows_across_requests():
    rows = [_row(1, "第一条"), _row(2, "第二条", role="bot", sender="机器人")]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_cold_enable": False})
    event, _ = _make_event()
    umo = event.unified_msg_origin

    req1 = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req1)
    assert [turn["role"] for turn in req1.contexts] == ["user", "assistant"]
    assert set(gcc._sync_state[umo]["injected_ids"]) == {1, 2}

    # A new group message arrives; the next request injects only that row.
    rows.append(_row(3, "第三条"))
    req2 = ProviderRequest(prompt="hi2")
    await gcc._inject_sync_blocks(event, req2)
    assert len(req2.contexts) == 1
    assert req2.contexts[0]["role"] == "user"
    assert "第三条" in req2.contexts[0]["content"]
    assert "第一条" not in req2.contexts[0]["content"]
    assert "第二条" not in req2.contexts[0]["content"]
    assert set(gcc._sync_state[umo]["injected_ids"]) == {1, 2, 3}

    # Nothing new: a further request injects nothing at all.
    req3 = ProviderRequest(prompt="hi3")
    await gcc._inject_sync_blocks(event, req3)
    assert req3.contexts == []


@pytest.mark.asyncio
async def test_consecutive_user_turns_are_merged_into_one():
    rows = [_row(1, "甲说"), _row(2, "乙说", sender="李四")]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_cold_enable": False})
    event, _ = _make_event()
    req = ProviderRequest(prompt="hi")

    await gcc._inject_sync_blocks(event, req)

    assert [turn["role"] for turn in req.contexts] == ["user"]
    content = req.contexts[0]["content"]
    assert "甲说" in content and "乙说" in content
    assert content.index("甲说") < content.index("乙说")
    assert all(turn["_no_save"] is True for turn in req.contexts)


@pytest.mark.asyncio
async def test_injected_contexts_alternate_roles():
    rows = [
        _row(1, "甲说"),
        _row(2, "乙说", sender="李四"),
        _row(3, "机器人第一句", role="bot", sender="机器人"),
        _row(4, "机器人第二句", role="bot", sender="机器人"),
        _row(5, "丙说"),
    ]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_cold_enable": False})
    event, _ = _make_event()
    req = ProviderRequest(prompt="hi")

    await gcc._inject_sync_blocks(event, req)

    roles = [turn["role"] for turn in req.contexts]
    assert roles == ["user", "assistant", "user"]
    assert all(left != right for left, right in zip(roles, roles[1:]))
    assert "机器人第一句" in req.contexts[1]["content"]
    assert "机器人第二句" in req.contexts[1]["content"]
    assert "丙说" in req.contexts[2]["content"]


def test_append_scene_turns_merges_with_existing_tail_role():
    from astrbot.builtin_stars.astrbot.group_chat_context import _append_scene_turns

    req = ProviderRequest(prompt="hi")
    req.contexts.append({"role": "assistant", "content": "上一条回复"})
    _append_scene_turns(
        req,
        [
            {"role": "assistant", "content": "机器人A", "_no_save": True},
            {"role": "assistant", "content": "机器人B", "_no_save": True},
            {"role": "user", "content": "张三：你好", "_no_save": True},
        ],
    )

    assert [turn["role"] for turn in req.contexts] == ["assistant", "user"]
    assert req.contexts[0]["content"] == "上一条回复\n机器人A\n机器人B"
    assert req.contexts[1]["content"] == "张三：你好"


@pytest.mark.asyncio
async def test_cold_snapshot_ids_are_not_reinjected_by_hot_sync():
    rows = [_row(1, "甲说"), _row(2, "机器人说", role="bot", sender="机器人")]
    gcc, _, _ = _make_gcc(rows=rows)  # both cold and hot sync enabled
    event, _ = _make_event()
    umo = event.unified_msg_origin

    req1 = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req1)
    assert [turn["role"] for turn in req1.contexts] == ["user", "assistant"]
    assert gcc._sync_state[umo]["cold_pending"] is False

    # The next request may run hot sync, but those rows are already covered.
    req2 = ProviderRequest(prompt="hi2")
    await gcc._inject_sync_blocks(event, req2)
    assert req2.contexts == []


@pytest.mark.asyncio
async def test_clear_session_drops_injected_ids():
    rows = [_row(1, "甲说")]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_cold_enable": False})
    event, _ = _make_event()
    umo = event.unified_msg_origin

    req1 = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req1)
    assert len(req1.contexts) == 1

    gcc.clear_session(umo)
    assert umo not in gcc._sync_state

    # Fresh state after a session clear: the rows may be injected again.
    req2 = ProviderRequest(prompt="hi2")
    await gcc._inject_sync_blocks(event, req2)
    assert len(req2.contexts) == 1
    assert "甲说" in req2.contexts[0]["content"]


@pytest.mark.asyncio
async def test_tracked_umos_are_bounded_and_evict_least_recently_used():
    from astrbot.builtin_stars.astrbot.group_chat_context import (
        GROUP_SYNC_MAX_TRACKED_UMOS,
    )

    gcc, _, _ = _make_gcc(rows=[_row(1, "x")])
    assert GROUP_SYNC_MAX_TRACKED_UMOS == 512
    assert gcc.max_tracked_umos == GROUP_SYNC_MAX_TRACKED_UMOS
    gcc.max_tracked_umos = 3

    umos = [f"aiocqhttp:GroupMessage:g{i}" for i in range(1, 5)]
    for umo in umos[:3]:
        assert await gcc.run_cold_sync(umo) is True
    assert gcc.tracked_umos() == umos[:3]
    assert gcc._known_umos == set(umos[:3])

    # Touching the oldest origin makes it the most recent one again.
    await gcc.run_cold_sync(umos[0])
    assert gcc.tracked_umos() == [umos[1], umos[2], umos[0]]

    # A fourth origin overflows the budget: the least recently used origin is
    # dropped, the others keep their state.
    await gcc.run_cold_sync(umos[3])
    assert gcc.tracked_umos() == [umos[2], umos[0], umos[3]]
    assert umos[1] not in gcc._sync_state
    assert umos[1] not in gcc._known_umos
    assert gcc._known_umos == set(gcc._sync_state)
    assert len(gcc._sync_state) == 3
    for umo in (umos[2], umos[0], umos[3]):
        assert gcc._sync_state[umo]["cold_block"]
        assert gcc._sync_state[umo]["cold_rows"]


@pytest.mark.asyncio
async def test_eviction_drops_every_piece_of_state_for_the_old_umo():
    gcc, _, _ = _make_gcc(
        rows=[_row(1, "甲说")], overrides={"group_sync_hot_enable": False}
    )
    gcc.max_tracked_umos = 1
    old_umo = "aiocqhttp:GroupMessage:old"
    new_umo = "aiocqhttp:GroupMessage:new"

    event, _ = _make_event(old_umo)
    await gcc.run_cold_sync(old_umo)
    req = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req)
    assert gcc._sync_state[old_umo]["injected_ids"]
    gcc.raw_records[old_umo].append("old buffered message")

    await gcc.run_cold_sync(new_umo)

    assert old_umo not in gcc._sync_state
    assert old_umo not in gcc._known_umos
    assert old_umo not in gcc.raw_records
    assert gcc._known_umos == {new_umo}
    assert gcc.tracked_umos() == [new_umo]
    assert gcc._sync_state[new_umo]["cold_block"]


@pytest.mark.asyncio
async def test_known_umos_set_stays_in_sync_with_sync_state():
    gcc, _, _ = _make_gcc(rows=[_row(1, "x")])
    gcc.max_tracked_umos = 2
    for name in ("a", "b", "c"):
        gcc._touch_umo(f"aiocqhttp:GroupMessage:{name}")

    assert gcc._known_umos == {
        "aiocqhttp:GroupMessage:b",
        "aiocqhttp:GroupMessage:c",
    }
    assert gcc.tracked_umos() == [
        "aiocqhttp:GroupMessage:b",
        "aiocqhttp:GroupMessage:c",
    ]


@pytest.mark.asyncio
async def test_cold_rows_store_minimal_fields_not_orm_records():
    from astrbot.builtin_stars.astrbot.group_chat_context import (
        GROUP_SYNC_COLD_HEADER,
        GROUP_SYNC_FOOTER,
        _ColdRow,
        _fit_sync_lines,
        _render_history_row,
    )

    rows = [_row(i, f"m{i}") for i in range(1, 6)]
    for row in rows:
        # Only a live ORM record carries heavy payload like this.
        row.orm_payload = object()

    gcc, _, _ = _make_gcc(rows=rows)
    umo = "aiocqhttp:GroupMessage:g1"
    assert await gcc.run_cold_sync(umo) is True

    cold_rows = gcc._sync_state[umo]["cold_rows"]
    assert len(cold_rows) == len(rows)
    for stored, source in zip(cold_rows, rows, strict=True):
        assert isinstance(stored, _ColdRow)
        assert stored is not source
        assert not hasattr(stored, "orm_payload")
        assert stored.id == source.id
        assert stored.created_at == source.created_at
        assert set(stored.content) == {"type", "message"}

    # The rendered block is unchanged by slimming the rows.
    expected_lines = _fit_sync_lines([_render_history_row(row) for row in rows])
    expected_block = (
        GROUP_SYNC_COLD_HEADER.format(minutes=10, count=len(expected_lines))
        + "\n".join(expected_lines)
        + GROUP_SYNC_FOOTER
    )
    assert gcc._sync_state[umo]["cold_block"] == expected_block


@pytest.mark.asyncio
async def test_cold_scene_injection_content_survives_slimming():
    from astrbot.builtin_stars.astrbot.group_chat_context import (
        _merge_consecutive_turns,
        _scene_turns,
    )

    rows = [
        _row(1, "甲说"),
        _row(2, "乙说", sender="李四"),
        _row(3, "机器人第一句", role="bot", sender="机器人"),
        _row(4, "丙说"),
    ]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_hot_enable": False})
    event, _ = _make_event()
    req = ProviderRequest(prompt="hi")

    await gcc._inject_sync_blocks(event, req)

    expected = _merge_consecutive_turns(_scene_turns(rows))
    assert [turn["role"] for turn in req.contexts] == [
        turn["role"] for turn in expected
    ]
    assert [turn["content"] for turn in req.contexts] == [
        turn["content"] for turn in expected
    ]
    assert all(turn.get("_no_save") is True for turn in req.contexts)


@pytest.mark.asyncio
async def test_restarted_instance_rebuilds_cold_snapshot_on_first_request():
    rows = [_row(i, f"m{i}") for i in range(1, 11)]
    umo = "aiocqhttp:GroupMessage:g1"
    overrides = {"group_sync_hot_enable": False}

    first, _, _ = _make_gcc(rows=rows, overrides=overrides)
    assert await first.run_cold_sync(umo) is True
    original_block = first._sync_state[umo]["cold_block"]
    assert "#10 " in original_block

    # Simulated process restart: brand new instance, empty in-memory state.
    restarted, _, _ = _make_gcc(rows=rows, overrides=overrides)
    assert restarted._known_umos == set()
    assert not restarted.tracked_umos()

    event, _ = _make_event(umo)
    req = ProviderRequest(prompt="hi")
    await restarted._inject_sync_blocks(event, req)

    state = restarted._sync_state[umo]
    assert umo in restarted._known_umos
    assert state["cold_block"] == original_block
    assert state["cold_rows"]
    assert state["cold_pending"] is False
    content = "\n".join(str(turn.get("content", "")) for turn in req.contexts)
    assert "m1" in content and "m10" in content


@pytest.mark.asyncio
async def test_pending_cold_state_without_rows_is_rebuilt_before_injection():
    rows = [_row(1, "甲说"), _row(2, "乙说", sender="李四")]
    gcc, _, _ = _make_gcc(rows=rows, overrides={"group_sync_hot_enable": False})
    event, _ = _make_event()
    umo = event.unified_msg_origin

    # Half-restored state: a pending snapshot with no rows left to inject, and
    # a fresh timestamp so the staleness check alone would not refetch.
    state = gcc._sync_state[umo]
    state["last_cold_at"] = time.monotonic()
    state["cold_pending"] = True
    state["cold_block"] = "<stale>"

    req = ProviderRequest(prompt="hi")
    await gcc._inject_sync_blocks(event, req)

    state = gcc._sync_state[umo]
    assert state["cold_block"] != "<stale>"
    assert state["cold_rows"]
    assert state["cold_pending"] is False
    content = "\n".join(str(turn.get("content", "")) for turn in req.contexts)
    assert "甲说" in content and "乙说" in content


def _long_rows(count: int, chars: int = 500):
    """Rows whose rendered lines are ~``chars`` CJK tokens each."""
    return [_row(i, f"标记{i:02d}" + "聊" * (chars - 4)) for i in range(1, count + 1)]


def test_fit_sync_lines_drops_oldest_on_token_budget():
    from astrbot.builtin_stars.astrbot.group_chat_context import (
        GROUP_SYNC_MAX_TOKENS,
        _fit_sync_lines,
    )
    from astrbot.core.context_budget import estimate_tokens

    lines = [f"第{i}行" + "字" * 200 for i in range(1, 9)]  # ~203 tokens each
    kept = _fit_sync_lines(lines)

    assert kept, "budget must still admit the newest lines"
    assert estimate_tokens("\n".join(kept)) <= GROUP_SYNC_MAX_TOKENS
    assert kept[0] != lines[0] and kept[-1] == lines[-1]
    assert lines[0] not in kept
    # Lines stay contiguous and ordered: a suffix of the input.
    assert kept == lines[len(lines) - len(kept) :]


@pytest.mark.asyncio
async def test_hot_sync_block_is_bounded_by_token_budget_not_characters():
    from astrbot.builtin_stars.astrbot.group_chat_context import (
        GROUP_SYNC_FOOTER,
        GROUP_SYNC_MAX_TOKENS,
    )
    from astrbot.core.context_budget import estimate_tokens

    rows = _long_rows(10, chars=500)  # 10 x ~500 CJK tokens >> 1600 budget
    gcc, _, _ = _make_gcc(
        rows=rows,
        overrides={
            "group_sync_cold_enable": False,
            "group_sync_scene_injection": False,
        },
    )
    event, _ = _make_event()
    req = ProviderRequest(prompt="hi")

    await gcc._inject_sync_blocks(event, req)

    assert len(req.extra_user_content_parts) == 1
    block = req.extra_user_content_parts[0].text
    # The newest rows survive, the oldest ones are dropped.
    assert "标记10" in block
    assert "标记09" in block
    assert "标记01" not in block
    # Body lines (between header and footer) stay inside the token budget.
    body = block.split("--- BEGIN GROUP HOT SYNC ---\n", 1)[1]
    body = body.rsplit(GROUP_SYNC_FOOTER, 1)[0]
    assert estimate_tokens(body) <= GROUP_SYNC_MAX_TOKENS
