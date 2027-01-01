"""Fact-ledger tests: the bottom observation layer and its derived views."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrbot.core.fact_ledger import (
    FACT_GATEWAY_INBOUND,
    FACT_REPLY_GUARD,
    TRUST_ADMIN,
    TRUST_MEMBER,
    TRUST_SYSTEM,
    build_fact,
    record_event_fact,
    session_fields,
    trust_of_event,
)
from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.pipeline.reply_guard import (
    apply_reply_guard,
    record_reply_guard_probe,
)


def _event(user_text: str = "在吗", umo: str = "aiocqhttp:GroupMessage:g1"):
    return SimpleNamespace(
        unified_msg_origin=umo,
        role="member",
        message_str=user_text,
        get_message_str=lambda: user_text,
        message_obj=SimpleNamespace(message_id="m-1", self_id="bot-9"),
        get_sender_id=lambda: "u-1",
        trace=SimpleNamespace(trace_id="trace-abc"),
    )


# --- pure helpers -------------------------------------------------------


def test_session_fields_decomposes_umo():
    fields = session_fields("aiocqhttp:GroupMessage:g1")
    assert fields == {
        "umo": "aiocqhttp:GroupMessage:g1",
        "platform_id": "aiocqhttp",
        "message_type": "GroupMessage",
        "session_id": "g1",
    }


def test_session_fields_keeps_colons_in_session_id():
    fields = session_fields("telegram:FriendMessage:chat:42")
    assert fields["session_id"] == "chat:42"
    assert fields["platform_id"] == "telegram"


def test_session_fields_survives_malformed_umo():
    assert session_fields("not-a-umo") == {"umo": "not-a-umo"}
    assert session_fields("") == {}
    assert session_fields(None) == {}


def test_trust_of_event_maps_admin_and_member():
    assert trust_of_event(SimpleNamespace(role="admin")) == TRUST_ADMIN
    assert trust_of_event(SimpleNamespace(role="member")) == TRUST_MEMBER
    assert trust_of_event(SimpleNamespace(role="")) == TRUST_MEMBER
    assert trust_of_event(SimpleNamespace()) == TRUST_MEMBER


def test_build_fact_carries_identity_and_trust():
    fact = build_fact(
        kind=FACT_REPLY_GUARD,
        event=_event(umo="aiocqhttp:GroupMessage:g1"),
        action="collapse",
        reason="dup_removed",
        stage="result_decorate",
        trust=TRUST_SYSTEM,
        payload={"length": 12},
    )
    assert fact["kind"] == FACT_REPLY_GUARD
    assert fact["platform_id"] == "aiocqhttp"
    assert fact["session_id"] == "g1"
    assert fact["message_type"] == "GroupMessage"
    assert fact["trust"] == TRUST_SYSTEM
    assert fact["trace_id"] == "trace-abc"
    assert fact["payload"] == {"length": 12}


# --- database round trip ------------------------------------------------


@pytest.mark.asyncio
async def test_fact_event_roundtrip_and_filters(temp_db):
    first = await temp_db.insert_fact_event(
        kind=FACT_GATEWAY_INBOUND,
        umo="aiocqhttp:GroupMessage:g1",
        platform_id="aiocqhttp",
        session_id="g1",
        message_type="GroupMessage",
        action="accept",
        trust=TRUST_MEMBER,
        payload={"wake": True},
    )
    second = await temp_db.insert_fact_event(
        kind=FACT_REPLY_GUARD,
        umo="aiocqhttp:FriendMessage:u1",
        platform_id="aiocqhttp",
        action="collapse",
        reason="dup_removed",
        trust=TRUST_SYSTEM,
    )
    assert isinstance(first, int) and isinstance(second, int)

    rows = await temp_db.list_fact_events(limit=10)
    assert [row.id for row in rows] == [second, first]  # newest first

    only_guard = await temp_db.list_fact_events(kind=FACT_REPLY_GUARD)
    assert len(only_guard) == 1
    assert only_guard[0].reason == "dup_removed"

    by_umo = await temp_db.list_fact_events(umo="aiocqhttp:GroupMessage:g1")
    assert len(by_umo) == 1
    assert by_umo[0].payload == {"wake": True}

    future = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
    assert await temp_db.list_fact_events(since=future) == []


@pytest.mark.asyncio
async def test_record_event_fact_is_best_effort_without_db():
    assert await record_event_fact(None, kind=FACT_REPLY_GUARD, event=_event()) is None


@pytest.mark.asyncio
async def test_record_event_fact_builds_row_from_event(temp_db):
    row_id = await record_event_fact(
        temp_db,
        kind=FACT_GATEWAY_INBOUND,
        event=_event(),
        stage="pipeline_ingress",
        action="accept",
        payload={"message_id": "m-1"},
    )
    assert row_id is not None
    rows = await temp_db.list_fact_events(kind=FACT_GATEWAY_INBOUND)
    assert len(rows) == 1
    row = rows[0]
    assert row.umo == "aiocqhttp:GroupMessage:g1"
    assert row.platform_id == "aiocqhttp"
    assert row.session_id == "g1"
    assert row.trust == TRUST_MEMBER
    assert row.trace_id == "trace-abc"
    assert row.payload == {"message_id": "m-1"}


# --- reply guard probe: fact row + derived counter ---------------------


@pytest.mark.asyncio
async def test_reply_guard_probe_writes_fact_and_hourly_counter(temp_db):
    event = _event(user_text="在吗")
    result = SimpleNamespace(chain=[Plain(text="好的。好的。")])
    probe = apply_reply_guard(event, result)

    assert probe["dup_removed"] is True
    assert probe["action"] == "collapse"
    assert probe["flags"] == ["dup_removed"]
    assert probe["fingerprint"]

    await record_reply_guard_probe(temp_db, event, probe)

    facts = await temp_db.list_fact_events(kind=FACT_REPLY_GUARD)
    assert len(facts) == 1
    fact = facts[0]
    assert fact.action == "collapse"
    assert fact.reason == "dup_removed"
    assert fact.trust == TRUST_SYSTEM
    assert fact.umo == "aiocqhttp:GroupMessage:g1"
    assert fact.payload["dup_removed"] is True
    assert fact.payload["length"] == len("好的。")

    async with temp_db.get_db() as session:
        from sqlalchemy import text

        row = (
            await session.execute(
                text(
                    "SELECT total, dup_removed, echo, empty FROM reply_guard_stats "
                    "WHERE platform_id = 'aiocqhttp'"
                )
            )
        ).one()
    assert tuple(row) == (1, 1, 0, 0)


@pytest.mark.asyncio
async def test_reply_guard_probe_records_echo_flag(temp_db):
    user_text = "嗯，那我就不多说了，有什么直接说吧@bot"
    event = _event(user_text=user_text)
    reply_text = "嗯，那我就不多说了，有什么直接说吧"
    result = SimpleNamespace(chain=[Plain(text=reply_text)])
    probe = apply_reply_guard(event, result)

    assert probe["echo"] is True
    assert probe["flags"] == ["echo"]
    # Default policy flags the echo, records it, and still lets it out.
    assert probe["action"] == "pass"
    assert probe["reason"] == "echo"
    assert probe["source"] == "rule:pass"
    assert probe["dropped"] is False
    assert result.chain[0].text == reply_text

    await record_reply_guard_probe(temp_db, event, probe)

    facts = await temp_db.list_fact_events(kind=FACT_REPLY_GUARD)
    assert len(facts) == 1
    assert facts[0].action == "pass"
    assert facts[0].reason == "echo"
    assert facts[0].payload["dropped"] is False
    assert facts[0].payload["source"] == "rule:pass"


# --- gateway boundary facts --------------------------------------------


@pytest.mark.asyncio
async def test_scheduler_gateway_ingress_and_egress_facts(temp_db):
    from astrbot.core.pipeline.scheduler import PipelineScheduler

    scheduler = PipelineScheduler.__new__(PipelineScheduler)
    scheduler.ctx = SimpleNamespace(db_helper=temp_db)
    scheduler._fact_tasks = set()

    ingress_event = _event(user_text="hello")
    scheduler._record_gateway_ingress(ingress_event)

    egress_event = _event(user_text="hello")
    egress_event._has_send_oper = True
    egress_event.get_result = lambda: SimpleNamespace(chain=[Plain(text="hi")])
    scheduler._record_gateway_egress(egress_event)

    silent_event = _event(user_text="hello")
    silent_event._has_send_oper = False
    silent_event.get_result = lambda: None
    scheduler._record_gateway_egress(silent_event)

    if scheduler._fact_tasks:
        await asyncio.gather(*list(scheduler._fact_tasks))

    inbound = await temp_db.list_fact_events(kind=FACT_GATEWAY_INBOUND)
    assert len(inbound) == 1
    assert inbound[0].action == "accept"
    assert inbound[0].payload["message_id"] == "m-1"
    assert inbound[0].payload["self_id"] == "bot-9"
    assert inbound[0].payload["wake"] is False
    assert inbound[0].payload["text_len"] == len("hello")

    outbound = await temp_db.list_fact_events(kind="gateway_outbound")
    assert len(outbound) == 1
    assert outbound[0].action == "sent"
    assert outbound[0].payload["components"] == 1
    assert outbound[0].payload["component_types"] == ["Plain"]


# --- platform message history gains umo / message_id -------------------


@pytest.mark.asyncio
async def test_history_rows_carry_umo_and_message_id(temp_db):
    from astrbot.core.platform_message_history_mgr import (
        PlatformMessageHistoryManager,
    )

    manager = PlatformMessageHistoryManager(temp_db)
    record = await manager.insert_message_chain(
        platform_id="aiocqhttp",
        user_id="aiocqhttp:GroupMessage:g1",
        message_chain=MessageChain([Plain(text="大家好")]),
        role="user",
        sender_id="u-1",
        sender_name="小林",
        max_messages=50,
        message_id="m-7",
    )
    assert record is not None
    assert record.umo == "aiocqhttp:GroupMessage:g1"
    assert record.message_id == "m-7"


@pytest.mark.asyncio
async def test_history_umo_column_backfills_legacy_rows(temp_db):
    from sqlalchemy import text

    # Simulate a legacy row written before the umo column existed.
    async with temp_db.get_db() as session:
        await session.execute(
            text(
                "INSERT INTO platform_message_history "
                "(created_at, updated_at, platform_id, user_id, content, is_active) "
                "VALUES (CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'aiocqhttp', "
                '\'aiocqhttp:GroupMessage:g9\', \'{"type": "user", "message": []}\', 1)'
            )
        )
        await session.commit()

    async with temp_db.engine.begin() as conn:
        await temp_db._ensure_platform_message_history_event_columns(conn)

    async with temp_db.get_db() as session:
        row = (
            await session.execute(
                text(
                    "SELECT umo FROM platform_message_history "
                    "WHERE user_id = 'aiocqhttp:GroupMessage:g9'"
                )
            )
        ).first()
    assert row is not None and row[0] == "aiocqhttp:GroupMessage:g9"
