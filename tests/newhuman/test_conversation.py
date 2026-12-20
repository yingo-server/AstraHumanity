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


async def test_objective_falls_back_to_requirement_on_error(tmp_path):
    service, _ = await _service(tmp_path)

    async def failing_llm(system: str, prompt: str) -> str:
        raise RuntimeError("down")

    persona, note = await append_requirement_round(
        service, "p1", "少说点废话", failing_llm
    )
    # The fallback is explicitly marked as un-summarised (never raw-as-is).
    assert note.text.startswith("（未生成摘要）")
    assert "少说点废话" in note.text
    # persona reply failed -> only the requirement is appended
    assert [m.role for m in persona.messages] == ["user"]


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


async def test_summarize_objective_empty_answer_falls_back(tmp_path):
    async def blank(system: str, prompt: str) -> str:
        return "   "

    note = await summarize_objective("要有礼貌", blank)
    assert note.startswith("（未生成摘要）") and "要有礼貌" in note
