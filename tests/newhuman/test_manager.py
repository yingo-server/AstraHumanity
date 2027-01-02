"""P2 — compatibility PersonaManager over the dynamic persona layer."""

from __future__ import annotations

import pytest

from astrbot.core.newhuman.manager import (
    SYSTEM_DEFAULT_PERSONA_ID,
    NewPersonaManager,
    PersonaRecord,
)
from astrbot.core.newhuman.models import PersonaContext
from astrbot.core.newhuman.render import render_chat_stage_instruction
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

pytestmark = pytest.mark.asyncio


class _FakeACM:
    def __init__(
        self, persona_id: str | None = None, default_conf: dict | None = None
    ) -> None:
        self.persona_id = persona_id
        self.default_conf = default_conf or {}

    def get_conf(self, umo=None):
        if self.persona_id is None:
            return {}
        return {
            "agent": {
                "runtime": "astrbot",
                "config": {"persona": {"persona_id": self.persona_id}},
            }
        }


class _ScopedTemplateACM(_FakeACM):
    def __init__(self, umo_templates: dict[str, str]) -> None:
        super().__init__(persona_id="p1")
        self.umo_templates = umo_templates
        self.default_conf = {
            "agent": {"runtime": "astrbot", "config": {"persona": {"persona_id": "p1"}}}
        }

    def get_conf(self, umo=None):
        conf = super().get_conf(umo)
        if umo in self.umo_templates:
            conf = {**conf, "newhuman": {"prompts": {"base": self.umo_templates[umo]}}}
        return conf


def _manager(tmp_path, acm=None):
    store = SQLitePersonaStore(str(tmp_path / "data_v4.db"))
    return NewPersonaManager(store=store, acm=acm)


async def test_initialize_ensures_default_persona(tmp_path):
    mgr = _manager(tmp_path)
    await mgr.initialize()
    assert [p.persona_id for p in mgr.personas] == [SYSTEM_DEFAULT_PERSONA_ID]
    assert any(p["name"] == SYSTEM_DEFAULT_PERSONA_ID for p in mgr.personas_v3)


async def test_create_get_update_delete(tmp_path):
    mgr = _manager(tmp_path)
    await mgr.initialize()

    rec = await mgr.create_persona("p1", system_prompt="你是一只猫。")
    assert isinstance(rec, PersonaRecord)
    assert rec.persona_id == "p1"
    assert "你是一只猫。" in rec.system_prompt
    assert rec.created_at is not None and rec.created_at.isoformat()

    got = await mgr.get_persona("p1")
    assert got.persona_id == "p1"

    updated = await mgr.update_persona("p1", system_prompt="你是狗。")
    assert "你是狗。" in updated.system_prompt

    with pytest.raises(ValueError):
        await mgr.get_persona("nope")
    with pytest.raises(ValueError):
        await mgr.create_persona("p1")

    await mgr.delete_persona("p1")
    with pytest.raises(ValueError):
        await mgr.get_persona("p1")


async def test_default_persona_cannot_be_deleted(tmp_path):
    mgr = _manager(tmp_path)
    await mgr.initialize()
    with pytest.raises(ValueError):
        await mgr.delete_persona(SYSTEM_DEFAULT_PERSONA_ID)


async def test_v3_view_and_default_lookup(tmp_path):
    mgr = _manager(tmp_path)
    await mgr.initialize()
    await mgr.create_persona("p1", system_prompt="你是一只猫。")

    persona = mgr.get_persona_v3_by_id("p1")
    assert persona is not None and persona["name"] == "p1"
    assert "你是一只猫。" in persona["prompt"]
    assert mgr.get_persona_v3_by_id(None) is None
    assert mgr.get_persona_v3_by_id("missing") is None
    # reserved default id always resolves
    assert mgr.get_persona_v3_by_id(SYSTEM_DEFAULT_PERSONA_ID) is not None


async def test_resolve_selected_persona_reads_robot_config(tmp_path):
    acm = _FakeACM(persona_id="p1")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.create_persona("p1", system_prompt="你是一只猫。")

    persona_id, persona, is_special = await mgr.resolve_selected_persona(
        umo="qq:group:123", platform_name="qq_official"
    )
    assert persona_id == "p1"
    assert persona is not None and persona["name"] == "p1"
    assert is_special is False

    default = await mgr.get_default_persona_v3("qq:group:123")
    assert default["name"] == "p1"


async def test_dynamic_requirement_round_flows_into_chat_prompt(tmp_path):
    """Talking to the persona (A) + objective notes (O) are the persona source."""
    mgr = _manager(tmp_path)
    await mgr.initialize()
    await mgr.create_persona("p1")
    ctx, note = await mgr.append_requirement(
        "p1",
        "说话要短，不要用感叹号",
        reply_text="好的，我记住了。",
        objective_text="用户要求说话简短且不使用感叹号。",
    )
    assert len(ctx.messages) == 2
    assert note.text == "用户要求说话简短且不使用感叹号。"

    rec = await mgr.get_persona("p1")
    # system_prompt is the editable base prompt; A is in the rendered prompt.
    assert rec.rendered_prompt.count("说话要短，不要用感叹号") == 1
    assert "说话要短，不要用感叹号" not in rec.system_prompt
    # Objective notes (O) are for the post-processor and never enter prompt (A).
    assert "用户要求说话简短" not in rec.rendered_prompt
    assert "用户要求说话简短" not in rec.system_prompt
    # Saving the editable system_prompt back must not duplicate the context.
    same = await mgr.update_persona("p1", system_prompt=rec.system_prompt)
    assert same.rendered_prompt.count("说话要短，不要用感叹号") == 1

    v3 = mgr.get_persona_v3_by_id("p1")
    assert v3 is not None and "说话要短" in v3["prompt"]


async def test_default_persona_follows_acm_default_conf(tmp_path):
    acm = _FakeACM(
        default_conf={
            "agent": {
                "runtime": "astrbot",
                "config": {"persona": {"persona_id": "p2"}},
            }
        }
    )
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.create_persona("p2")
    assert mgr.default_persona == "p2"
    assert mgr.selected_default_persona.persona_id == "p2"
    assert mgr.selected_default_persona_v3["name"] == "p2"
    # Per-session config (acm.get_conf) takes precedence for a given umo.
    acm.persona_id = "p2"
    default_v3 = await mgr.get_default_persona_v3("qq:group:1")
    assert default_v3["name"] == "p2"


async def test_legacy_fields_and_begin_dialogs_persist(tmp_path):
    db = str(tmp_path / "data_v4.db")
    mgr = NewPersonaManager(store=SQLitePersonaStore(db))
    await mgr.initialize()
    await mgr.create_persona(
        "p3",
        system_prompt="BASE",
        begin_dialogs=["hi", "hello"],
        tools=["t1"],
        skills=["s1"],
        custom_error_message="err",
        folder_id="f-1",
        sort_order=5,
    )
    await mgr.update_persona(
        "p3",
        begin_dialogs=["a", "b"],
        tools=None,
        skills=["s2"],
        custom_error_message="e2",
    )
    fresh = NewPersonaManager(store=SQLitePersonaStore(db))
    await fresh.initialize()
    rec = await fresh.get_persona("p3")
    assert rec.begin_dialogs == ["a", "b"]
    assert rec.tools is None
    assert rec.skills == ["s2"]
    assert rec.custom_error_message == "e2"
    assert rec.folder_id == "f-1"
    assert rec.sort_order == 5
    v3 = fresh.get_persona_v3_by_id("p3")
    assert v3["_begin_dialogs_processed"] == [
        {"role": "user", "content": "a", "_no_save": True},
        {"role": "assistant", "content": "b", "_no_save": True},
    ]
    assert [p.persona_id for p in await fresh.get_personas_by_folder("f-1")] == ["p3"]
    # Odd-length begin_dialogs are dropped (legacy rule).
    await fresh.update_persona("p3", begin_dialogs=["x", "y", "z"])
    assert fresh.get_persona_v3_by_id("p3")["_begin_dialogs_processed"] == []


class _FakeRawDb:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.deleted_folders = []

    async def delete_persona_folder(self, folder_id):
        self.deleted_folders.append(folder_id)


async def test_legacy_positional_ctor_and_record_compat(tmp_path):
    db_file = str(tmp_path / "data_v4.db")
    raw = _FakeRawDb(db_file)
    mgr = NewPersonaManager(raw, _FakeACM())
    await mgr.initialize()
    rec = await mgr.create_persona("p1", system_prompt="BASE")
    assert rec.id == "p1"
    dumped = rec.model_dump()
    assert dumped["persona_id"] == "p1" and dumped["system_prompt"] == "BASE"
    assert rec.dict() == dumped
    copy = rec.model_copy(update={"system_prompt": "X"})
    assert copy.system_prompt == "X" and rec.system_prompt == "BASE"
    # legacy db facade routes persona reads to the dynamic layer
    assert (await mgr.db.get_persona_by_id("p1")).persona_id == "p1"
    assert await mgr.db.get_persona_by_id("missing") is None
    assert [p.persona_id for p in await mgr.db.get_personas()] == ["default", "p1"]


async def test_update_folder_sort_and_delete_folder_detaches(tmp_path):
    raw = _FakeRawDb()
    store = SQLitePersonaStore(str(tmp_path / "data_v4.db"))
    mgr = NewPersonaManager(store=store, acm=_FakeACM(), db_helper=raw)
    await mgr.initialize()
    await mgr.create_persona("p1")
    await mgr.update_persona("p1", folder_id="f1", sort_order=7)
    rec = await mgr.get_persona("p1")
    assert rec.folder_id == "f1" and rec.sort_order == 7
    assert [p.persona_id for p in await mgr.get_personas_by_folder("f1")] == ["p1"]
    with pytest.raises(ValueError):
        await mgr.move_persona_to_folder("missing", "f1")
    await mgr.delete_folder("f1")
    assert raw.deleted_folders == ["f1"]
    assert (await mgr.get_persona("p1")).folder_id is None


async def test_webchat_implicit_default_uses_dynamic_default(tmp_path):
    acm = _FakeACM(persona_id="default")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.append_requirement(
        "default", "说话简短", objective_text="用户希望回复简短。"
    )

    persona_id, persona, is_special = await mgr.resolve_selected_persona(
        umo="webchat:FriendMessage:1", platform_name="webchat"
    )
    assert persona_id == "default"
    assert persona is not None
    # No chat_context_mode configured -> the shipped default applies, which is
    # "prompt" (safe default, unchanged legacy behaviour): the persona is
    # rendered into the system prompt and no memory turns are injected.
    # Memory mode is covered by the explicit _ModeACM("memory") tests below.
    assert "说话简短" in persona["prompt"]
    assert "_chat_memory_turns" not in persona
    assert is_special is False


async def test_empty_persona_id_falls_back_to_default(tmp_path):
    acm = _FakeACM(persona_id="")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    persona_id, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona_id == "default"
    assert persona is not None and persona["name"] == "default"


async def test_none_persona_id_disables_persona(tmp_path):
    acm = _FakeACM(persona_id="[%None]")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    persona_id, persona, is_special = await mgr.resolve_selected_persona(
        umo="webchat:FriendMessage:1", platform_name="webchat"
    )
    assert persona_id == "[%None]"
    assert persona is None and is_special is False


async def test_reload_umo_does_not_pollute_other_scope_prompt(tmp_path):
    acm = _ScopedTemplateACM({"umo:A": "PROMPT_A", "umo:B": "PROMPT_B"})
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.create_persona("p1")

    b = await mgr.get_default_persona_v3("umo:B")
    assert "PROMPT_B" in b["prompt"]
    assert mgr.get_persona_v3_by_id("p1", umo="umo:A") is not None
    assert (
        "PROMPT_A" not in (mgr.get_persona_v3_by_id("p1", umo="umo:A") or {})["prompt"]
    )
    awaited = await mgr.get_default_persona_v3("umo:A")
    assert "PROMPT_A" in awaited["prompt"]
    assert "PROMPT_B" not in awaited["prompt"]
    # An unrelated scope reload must not overwrite the global default cache.
    await mgr.reload("umo:B")
    assert mgr.default_persona == "p1"


class _ModeACM(_FakeACM):
    def __init__(self, mode: str, persona_id: str = "p1") -> None:
        super().__init__(persona_id=persona_id)
        self.mode = mode

    def get_conf(self, umo=None):
        conf = super().get_conf(umo)
        return {**conf, "newhuman": {"chat_context_mode": self.mode}}


async def test_resolve_selected_persona_memory_mode_by_default(tmp_path):
    acm = _ModeACM("memory")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.create_persona("p1")
    await mgr.append_requirement(
        "p1", "说话要短", reply_text="好的，我记住了。", objective_text="说话简短。"
    )

    _, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona is not None
    assert "说话要短" not in persona["prompt"]
    turns = persona["_chat_memory_turns"]
    assert turns[0] == {"role": "user", "content": "说话要短", "_no_save": True}
    assert turns[1] == {
        "role": "assistant",
        "content": "好的，我记住了。",
        "_no_save": True,
    }


async def test_resolve_selected_persona_prompt_mode_keeps_legacy(tmp_path):
    acm = _ModeACM("prompt")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.create_persona("p1")
    await mgr.append_requirement(
        "p1", "说话要短", reply_text="好的，我记住了。", objective_text="说话简短。"
    )

    _, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona is not None
    assert "说话要短" in persona["prompt"]
    assert "_chat_memory_turns" not in persona


def _expected_stage_prompt(persona_id: str, nonce: str) -> str:
    context = PersonaContext(persona_id=persona_id, name=persona_id)
    return render_chat_stage_instruction(context, sim_nonce=nonce)


async def test_resolve_selected_persona_memory_mode_applies_to_default_persona(
    tmp_path, monkeypatch
):
    """The system default persona has no A of its own — memory mode still applies."""
    acm = _ModeACM("memory", persona_id=SYSTEM_DEFAULT_PERSONA_ID)
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    # No append_requirement: the default persona's context is empty (no A).

    persona_id, persona, is_special = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona_id == SYSTEM_DEFAULT_PERSONA_ID
    assert persona is not None and is_special is False
    nonce = persona["_sim_nonce"]
    assert nonce
    assert persona["prompt"] == _expected_stage_prompt(SYSTEM_DEFAULT_PERSONA_ID, nonce)
    assert "【舞台说明】" in persona["prompt"]
    assert persona["_chat_memory_turns"] == []

    # Same shape when there is no context row at all (service returns None).
    async def _no_context(_persona_id):
        return None

    monkeypatch.setattr(mgr.service, "get_persona", _no_context)
    _, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona is not None
    nonce = persona["_sim_nonce"]
    assert nonce
    assert persona["prompt"] == _expected_stage_prompt(SYSTEM_DEFAULT_PERSONA_ID, nonce)
    assert persona["_chat_memory_turns"] == []


async def test_resolve_selected_persona_memory_mode_survives_context_failure(
    tmp_path, monkeypatch
):
    """A failing persona lookup degrades to an empty context, never to prompt mode."""
    acm = _ModeACM("memory", persona_id="p1")
    mgr = _manager(tmp_path, acm=acm)
    await mgr.initialize()
    await mgr.create_persona("p1")

    async def _boom(_persona_id):
        raise RuntimeError("persona store unavailable")

    monkeypatch.setattr(mgr.service, "get_persona", _boom)
    persona_id, persona, is_special = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona_id == "p1"
    assert persona is not None and is_special is False
    nonce = persona["_sim_nonce"]
    assert nonce
    assert persona["prompt"] == _expected_stage_prompt("p1", nonce)
    assert "【舞台说明】" in persona["prompt"]
    assert persona["_chat_memory_turns"] == []
