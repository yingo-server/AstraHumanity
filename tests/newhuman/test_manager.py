"""P2 — compatibility PersonaManager over the dynamic persona layer."""

from __future__ import annotations

import pytest

from astrbot.core.newhuman.manager import (
    NewPersonaManager,
    PersonaRecord,
    SYSTEM_DEFAULT_PERSONA_ID,
)
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

pytestmark = pytest.mark.asyncio


class _FakeACM:
    def __init__(self, persona_id: str | None = None) -> None:
        self.persona_id = persona_id

    def get_conf(self, umo=None):
        if self.persona_id is None:
            return {}
        return {
            "agent": {
                "runtime": "astrbot",
                "config": {"persona": {"persona_id": self.persona_id}},
            }
        }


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
