"""P1 — SQLite persistence for the dynamic persona layer ("AstraHumanity")."""

from __future__ import annotations

import sqlite3

import pytest

from astrbot.core.newhuman import (
    PersonaContext,
    PersonaContextService,
    PersonaMessage,
    PersonaObjective,
)
from astrbot.core.newhuman.service import DEFAULT_PERSONA_ID
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

pytestmark = pytest.mark.asyncio


def _db(tmp_path):
    return str(tmp_path / "data_v4.db")


async def test_save_get_roundtrip(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    persona = PersonaContext(
        persona_id="p1",
        name="人格1",
        messages=[
            PersonaMessage(role="user", content="说话短一点", seq=1),
            PersonaMessage(role="assistant", content="好。", seq=2),
        ],
        objectives=[
            PersonaObjective(text="用户希望说话简短。", round_index=1, seq=1),
        ],
        base_prompt="BASE",
        chat_prefix_prompt="PREFIX",
        postprocess_prompt="POST",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    await store.save(persona)

    loaded = await SQLitePersonaStore(_db(tmp_path)).get("p1")
    assert loaded == persona


async def test_get_missing_returns_none(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    assert await store.get("nope") is None
    assert await store.list() == []


async def test_list_is_ordered_and_isolated(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    await store.save(
        PersonaContext(
            persona_id="b",
            name="B",
            messages=[PersonaMessage(role="user", content="b-1", seq=1)],
            created_at="2026-01-02T00:00:00+00:00",
        )
    )
    await store.save(
        PersonaContext(
            persona_id="a",
            name="A",
            messages=[PersonaMessage(role="user", content="a-1", seq=1)],
            created_at="2026-01-01T00:00:00+00:00",
        )
    )
    personas = await store.list()
    assert [p.persona_id for p in personas] == ["a", "b"]
    assert personas[0].messages[0].content == "a-1"
    assert personas[1].messages[0].content == "b-1"


async def test_service_append_requirement_persists(tmp_path):
    """Dialog with a persona is read/write; each round appends A and one note O."""
    store = SQLitePersonaStore(_db(tmp_path))

    async def summarise(_persona: PersonaContext, requirement: str) -> str:
        return f"用户要求：{requirement}"

    service = PersonaContextService(store=store, summarizer=summarise)
    await service.create_persona("p1", name="人格1")
    persona, objective = await service.append_requirement(
        "p1",
        "说话短一点",
        reply_text="好的，我会记住。",
    )
    assert [m.role for m in persona.messages] == ["user", "assistant"]
    assert persona.messages[0].content == "说话短一点"
    assert persona.messages[1].content == "好的，我会记住。"
    assert objective.text == "用户要求：说话短一点"
    assert [o.text for o in persona.objectives] == ["用户要求：说话短一点"]

    # The note O never leaks into the main context A.
    assert all("用户要求：" not in m.content for m in persona.messages)

    # Persisted: a fresh store instance (as another process would) sees the same.
    reloaded = await SQLitePersonaStore(_db(tmp_path)).get(persona.persona_id)
    assert reloaded == persona


async def test_service_update_keeps_prompt_overrides(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    service = PersonaContextService(store=store)
    await service.create_persona("p1", name="人格1")
    await service.update_persona("p1", base_prompt="自定义基础提示")

    updated = await service.update_persona("p1", name="改名")
    assert updated.name == "改名"
    assert updated.base_prompt == "自定义基础提示"

    reloaded = await SQLitePersonaStore(_db(tmp_path)).get("p1")
    assert reloaded == updated
    # Clearing an override with "" falls back to the global default.
    cleared = await service.update_persona("p1", base_prompt="")
    assert cleared.base_prompt is None


async def test_delete_removes_persona_and_children(tmp_path):
    db = _db(tmp_path)
    store = SQLitePersonaStore(db)
    service = PersonaContextService(store=store)
    await service.create_persona("p1", name="人格1")
    await service.append_requirement("p1", "要求一", objective_text="用户要求了什么。")
    await service.create_persona("p2", name="人格2")

    await service.delete_persona("p1")
    assert await store.get("p1") is None
    assert await store.get("p2") is not None

    raw = sqlite3.connect(db)
    try:
        assert (
            raw.execute(
                "SELECT COUNT(*) FROM nh_persona_messages WHERE persona_id = ?",
                ("p1",),
            ).fetchone()[0]
            == 0
        )
        assert (
            raw.execute(
                "SELECT COUNT(*) FROM nh_persona_objectives WHERE persona_id = ?",
                ("p1",),
            ).fetchone()[0]
            == 0
        )
    finally:
        raw.close()


async def test_default_persona_is_protected(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    service = PersonaContextService(store=store)
    with pytest.raises(ValueError):
        await service.delete_persona(DEFAULT_PERSONA_ID)


async def test_duplicate_persona_id_is_rejected(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    service = PersonaContextService(store=store)
    await service.create_persona("p1")
    with pytest.raises(ValueError):
        await service.create_persona("p1")


async def test_save_twice_overwrites_not_duplicates(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    persona = PersonaContext(
        persona_id="p1",
        name="一",
        messages=[PersonaMessage(role="user", content="a", seq=1)],
    )
    await store.save(persona)
    persona.name = "二"
    persona.messages = [PersonaMessage(role="user", content="b", seq=1)]
    await store.save(persona)

    loaded = await store.get("p1")
    assert loaded is not None
    assert loaded.name == "二"
    assert [m.content for m in loaded.messages] == ["b"]
    assert len(await store.list()) == 1


async def test_ensure_default_creates_once(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    service = PersonaContextService(store=store)
    first = await service.ensure_default()
    second = await service.ensure_default()
    assert first.persona_id == second.persona_id == DEFAULT_PERSONA_ID
    assert len(await store.list()) == 1


async def test_shared_database_with_other_tables_is_safe(tmp_path):
    """The persona tables live next to AstrBot's own tables in data_v4.db."""
    db = _db(tmp_path)
    raw = sqlite3.connect(db)
    try:
        raw.execute("CREATE TABLE personas (persona_id TEXT PRIMARY KEY, prompt TEXT)")
        raw.execute("INSERT INTO personas VALUES ('old', 'static prompt')")
        raw.commit()
    finally:
        raw.close()

    store = SQLitePersonaStore(db)
    await store.save(PersonaContext(persona_id="new", name="新"))
    assert await store.get("new") is not None

    raw = sqlite3.connect(db)
    try:
        row = raw.execute(
            "SELECT prompt FROM personas WHERE persona_id = 'old'"
        ).fetchone()
        assert row[0] == "static prompt"
    finally:
        raw.close()


async def test_migrate_adds_missing_extra_json_column(tmp_path):
    db = _db(tmp_path)
    raw = sqlite3.connect(db)
    try:
        raw.execute(
            "CREATE TABLE nh_personas (persona_id TEXT PRIMARY KEY, "
            "name TEXT NOT NULL DEFAULT '', base_prompt TEXT, "
            "chat_prefix_prompt TEXT, postprocess_prompt TEXT, "
            "created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '')"
        )
        raw.execute(
            "INSERT INTO nh_personas (persona_id, name) VALUES ('old', '旧人格')"
        )
        raw.commit()
    finally:
        raw.close()
    store = SQLitePersonaStore(db)
    old = await store.get("old")
    assert old is not None and old.name == "旧人格" and old.extra == {}
    old.extra["folder_id"] = "f1"
    await store.save(old)
    again = SQLitePersonaStore(db)
    assert (await again.get("old")).extra == {"folder_id": "f1"}
    await again.initialize()  # idempotent


async def test_save_failure_rolls_back_old_state(tmp_path, monkeypatch):
    import astrbot.core.newhuman.sqlite_store as ss

    store = SQLitePersonaStore(_db(tmp_path))
    await store.save(
        PersonaContext(
            persona_id="p1",
            name="v1",
            messages=[PersonaMessage(role="user", content="a", seq=1)],
        )
    )

    def boom(_items):
        raise RuntimeError("boom")

    monkeypatch.setattr(ss, "_normalise_seqs", boom)
    with pytest.raises(RuntimeError):
        await store.save(
            PersonaContext(
                persona_id="p1",
                name="v2",
                messages=[PersonaMessage(role="user", content="b", seq=1)],
            )
        )
    loaded = await SQLitePersonaStore(_db(tmp_path)).get("p1")
    assert loaded is not None and loaded.name == "v1"
    assert [m.content for m in loaded.messages] == ["a"]


async def test_concurrent_append_requirement_serialised(tmp_path):
    import asyncio

    store = SQLitePersonaStore(_db(tmp_path))
    service = PersonaContextService(store=store)

    async def summarise(_persona, requirement):
        return f"note:{requirement}"

    service.summarizer = summarise
    await service.create_persona("p1")
    await asyncio.gather(
        *[
            service.append_requirement("p1", f"r{i}", reply_text=f"a{i}")
            for i in range(5)
        ]
    )
    got = await SQLitePersonaStore(_db(tmp_path)).get("p1")
    assert got is not None
    assert len(got.messages) == 10 and len(got.objectives) == 5
    assert sorted(m.seq for m in got.messages) == list(range(1, 11))
    assert sorted(o.round_index for o in got.objectives) == [1, 2, 3, 4, 5]
    assert len({o.text for o in got.objectives}) == 5


async def test_save_rejects_unserialisable_extra_without_clobbering(tmp_path):
    store = SQLitePersonaStore(str(tmp_path / "extra.db"))
    await store.initialize()
    await store.save(
        PersonaContext(persona_id="p1", extra={"folder_id": "f1", "sort_order": 2})
    )
    ctx = await store.get("p1")
    ctx.extra["tools"] = {1, 2}  # not JSON-serialisable
    with pytest.raises(ValueError):
        await store.save(ctx)

    reloaded = await store.get("p1")
    assert reloaded.extra["folder_id"] == "f1"
    assert reloaded.extra["sort_order"] == 2


async def test_create_across_two_stores_is_atomic(tmp_path):
    """Two stores on the same DB cannot both create the same persona id."""
    from astrbot.core.newhuman.service import PersonaAlreadyExistsError

    db_path = _db(tmp_path)
    svc_a = PersonaContextService(store=SQLitePersonaStore(db_path))
    svc_b = PersonaContextService(store=SQLitePersonaStore(db_path))
    # Simulate the TOCTOU window: both see no existing row before writing.
    assert await svc_a.store.get("race") is None
    assert await svc_b.store.get("race") is None
    await svc_a.store.create(PersonaContext(persona_id="race", name="A"))
    with pytest.raises(PersonaAlreadyExistsError):
        await svc_b.store.create(PersonaContext(persona_id="race", name="B"))
    # The first writer survives untouched (no silent overwrite).
    loaded = await svc_a.store.get("race")
    assert loaded is not None and loaded.name == "A"


async def test_schema_version_recorded(tmp_path):
    store = SQLitePersonaStore(_db(tmp_path))
    await store.initialize()
    async with store._connect() as db:
        rows = await (
            await db.execute(
                "SELECT value FROM nh_meta WHERE key = 'nh_schema_version'"
            )
        ).fetchall()
    assert rows and int(rows[0][0]) >= 1
