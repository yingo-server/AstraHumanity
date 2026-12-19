"""P3 — post-processor hook (decision: pass / rewrite / refuse)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from newhuman import PersonaContextService
from newhuman.postprocess import Decision
from newhuman.postprocess_hook import postprocess_agent_response, run_postprocess
from newhuman.sqlite_store import SQLitePersonaStore

pytestmark = pytest.mark.asyncio


async def _service_with_persona(tmp_path):
    store = SQLitePersonaStore(str(tmp_path / "data_v4.db"))
    service = PersonaContextService(store=store)
    await service.create_persona("p1", name="人格1")
    await service.append_requirement(
        "p1", "说话别太长", objective_text="用户希望回复简短。"
    )
    return service


async def test_run_postprocess_rewrite(tmp_path):
    service = await _service_with_persona(tmp_path)
    seen = {}

    async def llm_call(system: str, prompt: str) -> str:
        seen["system"] = system
        seen["prompt"] = prompt
        return '{"decision": "rewrite", "text": "好的。", "reason": "太长"}'

    result = await run_postprocess(
        service, "p1", "好的，好的，我明白你的意思了。", llm_call
    )
    assert result.decision is Decision.REWRITE
    assert result.text == "好的。"
    assert "用户希望回复简短。" in seen["prompt"]
    assert "好的，好的，我明白你的意思了。" in seen["prompt"]


async def test_run_postprocess_llm_error_passes_through(tmp_path):
    service = await _service_with_persona(tmp_path)

    async def boom(system: str, prompt: str) -> str:
        raise RuntimeError("down")

    result = await run_postprocess(service, "p1", "原文", boom)
    assert result.decision is Decision.PASS
    assert result.text == "原文"


class _FakeProvider:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    async def text_chat(self, prompt=None, system_prompt=None, **_):
        self.calls += 1
        return SimpleNamespace(completion_text=self.reply)


async def _return(value):
    return value


def _agent_ctx(service, provider, persona_id="p1"):
    class _PersonaMgr:
        def __init__(self) -> None:
            self.service = service

        async def resolve_selected_persona(self, *, umo, platform_name):
            return persona_id, {"name": persona_id, "prompt": ""}, False

    star_ctx = SimpleNamespace(
        persona_manager=_PersonaMgr(),
        get_using_provider_async=lambda umo: _return(provider),
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:group:1",
        get_platform_name=lambda: "qq_official",
    )
    return SimpleNamespace(context=star_ctx, event=event)


async def test_hook_rewrites_candidate(tmp_path):
    service = await _service_with_persona(tmp_path)
    provider = _FakeProvider('{"decision": "rewrite", "text": "嗯。"}')
    response = SimpleNamespace(completion_text="嗯，好的呀！！！", result_chain=None)

    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.REWRITE
    assert response.completion_text == "嗯。"
    assert provider.calls == 1


async def test_hook_refuses_with_empty_text(tmp_path):
    service = await _service_with_persona(tmp_path)
    provider = _FakeProvider('{"decision": "refuse", "reason": "不符合人格"}')
    response = SimpleNamespace(completion_text="不该说这句", result_chain="chain")

    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.REFUSE
    assert response.completion_text == ""
    assert response.result_chain is None


async def test_hook_pass_keeps_candidate_untouched(tmp_path):
    service = await _service_with_persona(tmp_path)
    provider = _FakeProvider('{"decision": "pass"}')
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.PASS
    assert response.completion_text == "在啊。"


async def test_hook_skips_legacy_persona_manager(tmp_path):
    """Legacy PersonaManager (no .service) -> postprocess is skipped."""
    provider = _FakeProvider('{"decision": "refuse"}')
    ctx = SimpleNamespace(
        context=SimpleNamespace(
            persona_manager=SimpleNamespace(),
            get_using_provider_async=lambda umo: _return(provider),
        ),
        event=SimpleNamespace(unified_msg_origin="u", get_platform_name=lambda: "q"),
    )
    response = SimpleNamespace(completion_text="原样", result_chain=None)
    assert await postprocess_agent_response(ctx, response) is None
    assert response.completion_text == "原样"
    assert provider.calls == 0
