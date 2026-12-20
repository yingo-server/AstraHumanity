"""P4 — persona-creation conversation round (reply + objective note + persist)."""

from __future__ import annotations

import pytest

from astrbot.core.newhuman import PersonaContextService
from astrbot.core.newhuman.conversation import (
    append_requirement_round,
    generate_persona_reply,
    summarize_objective,
)
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

pytestmark = pytest.mark.asyncio


async def _service(tmp_path):
    store = SQLitePersonaStore(str(tmp_path / "data_v4.db"))
    service = PersonaContextService(store=store)
    await service.create_persona("p1", name="人格1")
    return service, store


async def test_append_requirement_round_writes_A_and_O(tmp_path):
    service, store = await _service(tmp_path)
    calls: list[tuple[str, str]] = []

    async def llm_call(system: str, prompt: str) -> str:
        calls.append((system, prompt))
        if "记录员" in system:
            return "用户要求说话简短，避免感叹号。"
        return "好的，我会尽量说得简短。"

    persona, note = await append_requirement_round(
        service, "p1", "以后说话短一点，别用感叹号", llm_call
    )
    # A: requirement + persona reply
    assert [m.role for m in persona.messages] == ["user", "assistant"]
    assert persona.messages[0].content == "以后说话短一点，别用感叹号"
    assert persona.messages[1].content == "好的，我会尽量说得简短。"
    # O: one objective note from the summariser
    assert note.text == "用户要求说话简短，避免感叹号。"

    # persisted and reloadable
    reloaded = await SQLitePersonaStore(str(tmp_path / "data_v4.db")).get("p1")
    assert reloaded == persona

    # two LLM calls: reply (chat prompt) then objective summary
    assert len(calls) == 2
    assert "记录员" in calls[1][0]
    assert "以后说话短一点" in calls[1][1]


async def test_model_failure_aborts_round_without_writing(tmp_path):
    from astrbot.core.newhuman.conversation import PersonaConversationError

    service, _ = await _service(tmp_path)

    async def failing_llm(system: str, prompt: str) -> str:
        raise RuntimeError("down")

    with pytest.raises(PersonaConversationError):
        await append_requirement_round(service, "p1", "少说点废话", failing_llm)
    # Nothing is persisted on a failed round (no placeholder A / O).
    persona = await service.require_persona("p1")
    assert persona.messages == [] and persona.objectives == []


async def test_second_round_sees_recent_context(tmp_path):
    service, _ = await _service(tmp_path)
    prompts: list[str] = []

    async def llm_call(system: str, prompt: str) -> str:
        prompts.append(prompt)
        if "记录员" in system:
            return "用户要求说短句。"
        return "好。"

    await append_requirement_round(service, "p1", "第一轮要求", llm_call)
    prompts.clear()
    await append_requirement_round(service, "p1", "第二轮要求", llm_call)

    # the summariser got the recent conversation as context on the 2nd round
    summary_prompt = prompts[1]
    assert "第一轮要求" in summary_prompt
    assert "第二轮要求" in summary_prompt


async def test_generate_persona_reply_uses_creation_system_prompt(tmp_path):
    import re

    service, _ = await _service(tmp_path)
    await service.append_requirement(
        "p1", "说话简短", reply_text="好的", objective_text="用户要求简短。"
    )
    persona = await service.require_persona("p1")
    seen = {}

    async def llm_call(system: str, prompt: str) -> str:
        seen["system"] = system
        seen["prompt"] = prompt
        return "  你好  "

    reply = await generate_persona_reply(service, persona, "再说一次", llm_call)
    assert reply == "你好"
    assert seen["prompt"] == "再说一次"
    system = seen["system"]
    # Creation prompt includes the persona context, fenced with one fresh nonce.
    assert "【此前的人格对话】" in system
    assert "说话简短" in system
    match = re.findall(r"<<<DATA:([0-9a-f]{16}):persona_dialogue>>>", system)
    assert len(match) == 1
    nonce = match[0]
    assert f"<<<END:{nonce}:persona_dialogue>>>" in system
    assert system.count(f"<<<DATA:{nonce}:persona_dialogue>>>") == 1
    # The chat prefix (test wording) must not leak into the creation prompt.
    assert "这是对你人格的测试" not in system


async def test_summarize_objective_empty_answer_raises(tmp_path):
    from astrbot.core.newhuman.conversation import PersonaConversationError

    async def blank(system: str, prompt: str) -> str:
        return "   "

    with pytest.raises(PersonaConversationError):
        await summarize_objective("要有礼貌", blank)


async def test_manager_provider_getter_drives_round(tmp_path):
    from types import SimpleNamespace

    from astrbot.core.newhuman.manager import NewPersonaManager
    from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

    class _Provider:
        async def text_chat(self, prompt=None, system_prompt=None, **_):
            if "记录员" in (system_prompt or ""):
                return SimpleNamespace(completion_text="用户希望人格简短。")
            return SimpleNamespace(completion_text="好的，我会简短。")

    manager = NewPersonaManager(
        store=SQLitePersonaStore(str(tmp_path / "m.db"))
    )
    await manager.initialize()
    await manager.create_persona("p1")

    async def getter(umo):
        return _Provider()

    manager.set_provider_getter(getter)
    persona, objective = await manager.append_requirement_with_llm(
        "p1", "说话简短点"
    )
    assert objective.text == "用户希望人格简短。"
    assert [m.role for m in persona.messages] == ["user", "assistant"]

    from astrbot.core.newhuman.manager import PersonaProviderUnavailableError

    manager2 = NewPersonaManager(store=SQLitePersonaStore(str(tmp_path / "m2.db")))
    await manager2.initialize()
    await manager2.create_persona("p2")
    with pytest.raises(PersonaProviderUnavailableError):
        await manager2.append_requirement_with_llm("p2", "要求")


async def test_append_requirement_validates_and_does_not_deadlock(tmp_path):
    import asyncio

    service, _ = await _service(tmp_path)
    assert await service.get_persona("p1") is not None

    with pytest.raises(ValueError):
        await service.append_requirement("p1", "   ")
    with pytest.raises(ValueError):
        await service.append_requirement("p1", "x" * 4001)
    with pytest.raises(ValueError):
        await service.append_requirement("p1", 123)  # type: ignore[arg-type]

    async def summarizer(persona, text):
        # Re-enters the service while summarising: must not deadlock.
        await service.create_persona("side-effect")
        return "用户希望简短。"

    service.summarizer = summarizer
    persona, objective = await asyncio.wait_for(
        service.append_requirement("p1", "简短点"), timeout=5
    )
    assert objective.text == "用户希望简短。"
    assert [m.content for m in persona.messages] == ["简短点"]


async def test_provider_error_role_refuses_round(tmp_path):
    from types import SimpleNamespace

    from astrbot.core.newhuman.conversation import PersonaConversationError
    from astrbot.core.newhuman.manager import NewPersonaManager
    from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

    class _ErrProvider:
        async def text_chat(self, prompt=None, system_prompt=None, **_):
            return SimpleNamespace(role="err", completion_text="upstream error")

    manager = NewPersonaManager(
        store=SQLitePersonaStore(str(tmp_path / "err.db"))
    )
    await manager.initialize()
    await manager.create_persona("p-err")

    async def getter(umo):
        return _ErrProvider()

    manager.set_provider_getter(getter)
    with pytest.raises(PersonaConversationError):
        await manager.append_requirement_with_llm("p-err", "说话温柔一点")
    ctx = await manager.get_persona_context("p-err")
    assert ctx.messages == [] and ctx.objectives == []
