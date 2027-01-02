"""P3 — post-processor hook (decision: pass / rewrite / refuse)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.newhuman import PersonaContextService
from astrbot.core.newhuman.postprocess import Decision
from astrbot.core.newhuman.postprocess_hook import (
    postprocess_agent_response,
    run_postprocess,
)
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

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


async def test_run_postprocess_llm_error_refuses(tmp_path):
    """Fail closed: an unavailable reviewer must not release unchecked text."""
    service = await _service_with_persona(tmp_path)

    async def boom(system: str, prompt: str) -> str:
        raise RuntimeError("down")

    result = await run_postprocess(service, "p1", "原文", boom)
    assert result.decision is Decision.REFUSE
    assert result.text == ""
    assert result.parsed is False


async def test_unparsable_output_refuses(tmp_path):
    from astrbot.core.newhuman.postprocess import parse_postprocess_result

    result = parse_postprocess_result("我觉得可以发，没有 JSON", "原文")
    assert result.decision is Decision.REFUSE
    assert result.text == ""
    assert result.parsed is False

    no_text = parse_postprocess_result('{"decision": "rewrite"}', "原文")
    assert no_text.decision is Decision.REFUSE

    # A usable decision fenced / surrounded by prose is still honoured.
    ok = parse_postprocess_result(
        '好的：\n```json\n{"decision": "rewrite", "text": "嗯"}\n```', "原文"
    )
    assert ok.decision is Decision.REWRITE and ok.text == "嗯"
    # Free text around a verdict is not trusted: only whole JSON / fenced JSON.
    prose = parse_postprocess_result('I think {"decision": "pass"}', "原文")
    assert prose.decision is Decision.REFUSE
    # Conflicting decisions across blocks are refused.
    conflict = parse_postprocess_result(
        '```json\n{"decision": "pass"}\n```\n```json\n{"decision": "refuse"}\n```',
        "原文",
    )
    assert conflict.decision is Decision.REFUSE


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
        get_config=lambda umo=None: {"newhuman": {"postprocess": {"enable": True}}},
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


class _FakeLLMResponse:
    """Mimics AstrBot LLMResponse: setter edits the chain, getter prefers it."""

    def __init__(self, result_chain):
        self.result_chain = result_chain
        self._completion_text = ""
        self.reasoning_content = "thinking"

    @property
    def completion_text(self):
        if self.result_chain:
            return self.result_chain
        return self._completion_text

    @completion_text.setter
    def completion_text(self, value):
        if self.result_chain:
            self.result_chain = value
        else:
            self._completion_text = value


async def test_rewrite_replaces_chained_text_and_clears_reasoning():
    from astrbot.core.newhuman.postprocess import PostprocessResult
    from astrbot.core.newhuman.postprocess_hook import _apply

    resp = _FakeLLMResponse(result_chain="chained-original")
    _apply(PostprocessResult(Decision.REWRITE, "改好了"), resp)
    assert resp.result_chain is None
    assert resp.completion_text == "改好了"

    resp2 = _FakeLLMResponse(result_chain="chained-original")
    _apply(PostprocessResult(Decision.REFUSE, ""), resp2)
    assert resp2.result_chain is None
    assert resp2.completion_text == ""
    assert resp2.reasoning_content is None


def _ctx_with(mgr, provider_getter, postprocess=None):
    pp = {"enable": True}
    if postprocess:
        pp.update(postprocess)
    star = SimpleNamespace(
        persona_manager=mgr,
        get_using_provider_async=provider_getter,
        get_config=lambda umo=None: {"newhuman": {"postprocess": pp}},
    )
    event = SimpleNamespace(unified_msg_origin="q:g:1", get_platform_name=lambda: "qq")
    return SimpleNamespace(context=star, event=event)


async def _ok_provider(provider):
    return provider


async def _none_provider():
    return None


async def _raises_provider():
    raise RuntimeError("provider lookup failed")


async def test_fail_closed_paths(tmp_path):
    """With on_error=refuse, every reviewer-infrastructure failure holds the reply."""
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()

    class _Mgr:
        def __init__(self, svc):
            self.service = svc

        async def resolve_selected_persona(self, *, umo, platform_name):
            return "p1", {"name": "p1", "prompt": ""}, False

    class _RaiseMgr(_Mgr):
        async def resolve_selected_persona(self, *, umo, platform_name):
            raise RuntimeError("resolve failed")

    provider = _FakeProvider('{"decision": "pass"}')

    async def getter(umo):
        return provider

    strict = {"on_error": "refuse"}

    # 1) event missing
    star = SimpleNamespace(
        persona_manager=_Mgr(service),
        get_using_provider_async=getter,
        get_config=lambda umo=None: {
            "newhuman": {"postprocess": {"enable": True, **strict}}
        },
    )
    resp = SimpleNamespace(completion_text="原文", result_chain=None)
    res = await postprocess_agent_response(
        SimpleNamespace(context=star, event=None), resp
    )
    assert res is not None and res.decision is Decision.REFUSE
    assert resp.completion_text == ""

    # 2) resolve raises
    resp2 = SimpleNamespace(completion_text="原文", result_chain=None)
    res2 = await postprocess_agent_response(
        _ctx_with(_RaiseMgr(service), getter, strict), resp2
    )
    assert res2 is not None and res2.decision is Decision.REFUSE
    assert resp2.completion_text == ""

    # 3) provider lookup raises
    resp3 = SimpleNamespace(completion_text="原文", result_chain=None)
    res3 = await postprocess_agent_response(
        _ctx_with(_Mgr(service), _raises_provider, strict), resp3
    )
    assert res3 is not None and res3.decision is Decision.REFUSE
    assert resp3.completion_text == ""

    # 4) provider None
    resp4 = SimpleNamespace(completion_text="原文", result_chain=None)
    res4 = await postprocess_agent_response(
        _ctx_with(_Mgr(service), _none_provider, strict), resp4
    )
    assert res4 is not None and res4.decision is Decision.REFUSE
    assert resp4.completion_text == ""
    assert provider.calls == 0


async def test_on_error_default_is_fail_closed(tmp_path):
    """Gate G2: a reviewer outage must refuse, never release unchecked text."""
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()

    class _Mgr:
        def __init__(self, svc):
            self.service = svc

        async def resolve_selected_persona(self, *, umo, platform_name):
            return "p1", {"name": "p1", "prompt": ""}, False

    provider = _FakeProvider('{"decision": "pass"}')

    async def getter(umo):
        return provider

    resp = SimpleNamespace(completion_text="原文", result_chain=None)
    res = await postprocess_agent_response(
        _ctx_with(_Mgr(service), _none_provider), resp
    )
    assert res is not None and res.decision is Decision.REFUSE
    assert res.parsed is False
    assert resp.completion_text == ""


async def test_on_error_pass_is_treated_as_refuse(tmp_path):
    """The legacy ``on_error: pass`` value can no longer release a reply."""
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()

    class _Mgr:
        def __init__(self, svc):
            self.service = svc

        async def resolve_selected_persona(self, *, umo, platform_name):
            return "p1", {"name": "p1", "prompt": ""}, False

    class _FailingProvider:
        calls = 0

        async def text_chat(self, prompt=None, system_prompt=None, **_):
            self.calls += 1
            return SimpleNamespace(role="err", completion_text="")

    provider = _FailingProvider()

    async def getter(umo):
        return provider

    resp = SimpleNamespace(completion_text="原文", result_chain=None)
    res = await postprocess_agent_response(
        _ctx_with(_Mgr(service), getter, {"on_error": "pass"}), resp
    )
    assert res is not None and res.decision is Decision.REFUSE
    assert resp.completion_text == ""
    assert provider.calls >= 1


async def test_unknown_persona_id_falls_back_to_default(tmp_path):
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()

    class _Mgr:
        def __init__(self, svc):
            self.service = svc

        async def resolve_selected_persona(self, *, umo, platform_name):
            return "_chatui_default_", None, True

    provider = _FakeProvider('{"decision": "pass"}')

    async def getter(umo):
        return provider

    resp = SimpleNamespace(completion_text="在啊。", result_chain=None)
    result = await postprocess_agent_response(_ctx_with(_Mgr(service), getter), resp)
    assert result is not None and result.decision is Decision.PASS
    assert resp.completion_text == "在啊。"
    # The default persona has no objective notes yet -> reviewed without an LLM.
    assert provider.calls == 0


async def test_disabled_persona_skips_review(tmp_path):
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()
    provider = _FakeProvider('{"decision": "refuse"}')
    ctx = _agent_ctx(service, provider, persona_id="[%None]")
    response = SimpleNamespace(completion_text="原文", result_chain=None)
    result = await postprocess_agent_response(ctx, response)
    assert result is None
    assert response.completion_text == "原文"
    assert provider.calls == 0


async def test_unknown_persona_skips_review(tmp_path):
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()
    provider = _FakeProvider('{"decision": "refuse"}')
    ctx = _agent_ctx(service, provider, persona_id="deleted-persona")
    response = SimpleNamespace(completion_text="原文", result_chain=None)
    result = await postprocess_agent_response(ctx, response)
    assert result is None
    assert response.completion_text == "原文"
    assert provider.calls == 0


async def test_long_candidate_is_reviewed_in_segments_not_refused(tmp_path):
    service = await _service_with_persona(tmp_path)
    provider = _FakeProvider('{"decision": "pass"}')
    long_text = ("第一段内容。" * 900) + "\n" + ("第二段内容。" * 900)
    assert len(long_text) > 8000
    response = SimpleNamespace(completion_text=long_text, result_chain=None)
    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.PASS
    assert response.completion_text == long_text
    assert provider.calls >= 2


async def test_unparsable_reviewer_output_is_retried_once(tmp_path):
    service = await _service_with_persona(tmp_path)
    replies = ["不是JSON", '{"decision": "pass"}']

    class _FlakyProvider:
        calls = 0

        async def text_chat(self, prompt=None, system_prompt=None, **_):
            text = replies[min(self.calls, len(replies) - 1)]
            self.calls += 1
            return SimpleNamespace(completion_text=text)

    provider = _FlakyProvider()
    response = SimpleNamespace(completion_text="原文", result_chain=None)
    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.PASS
    assert response.completion_text == "原文"
    assert provider.calls == 2


def test_mixed_example_and_real_decision_refuses():
    from astrbot.core.newhuman.postprocess import parse_postprocess_result

    mixed = '示例：\n```json\n{"decision": "pass"}\n```\n结果 {"decision": "refuse"}'
    res = parse_postprocess_result(mixed, "原文")
    assert res.decision is Decision.REFUSE and res.parsed is False

    two_same = (
        '```json\n{"decision": "rewrite", "text": "示例"}\n```\n'
        '```json\n{"decision": "rewrite", "text": "真实改写"}\n```'
    )
    res2 = parse_postprocess_result(two_same, "原文")
    assert res2.decision is Decision.REFUSE and res2.parsed is False


async def test_postprocess_disabled_by_default(tmp_path):
    service = await _service_with_persona(tmp_path)
    await service.ensure_default()
    provider = _FakeProvider('{"decision": "refuse"}')

    class _Mgr:
        def __init__(self, svc):
            self.service = svc

        async def resolve_selected_persona(self, *, umo, platform_name):
            return "p1", {"name": "p1", "prompt": ""}, False

    star = SimpleNamespace(
        persona_manager=_Mgr(service),
        get_using_provider_async=_return_provider(provider),
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:group:1",
        get_platform_name=lambda: "qq_official",
    )
    response = SimpleNamespace(completion_text="在的", result_chain=None)
    result = await postprocess_agent_response(
        SimpleNamespace(context=star, event=event), response
    )
    assert result is None
    assert response.completion_text == "在的"
    assert provider.calls == 0


def _return_provider(provider):
    async def getter(umo):
        return provider

    return getter


@pytest.mark.asyncio
async def test_hook_repairs_style_refusal_instead_of_dropping_reply(tmp_path):
    service = await _service_with_persona(tmp_path)

    class _SequenceProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.replies = [
                '{"decision": "refuse", "reason": "语气过于热情"}',
                "……有事就说，别废话。",
            ]

        async def text_chat(self, prompt=None, system_prompt=None, **_):
            reply = self.replies[self.calls]
            self.calls += 1
            return SimpleNamespace(completion_text=reply)

    provider = _SequenceProvider()
    response = SimpleNamespace(
        completion_text="有什么我可以帮你的吗！", result_chain=None
    )

    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.REWRITE
    assert response.completion_text == "……有事就说，别废话。"
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_long_reply_segment_refusal_gets_optimistic_repair(tmp_path):
    service = await _service_with_persona(tmp_path)

    class _SeqProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.repairs: list[str] = []

        async def text_chat(self, prompt=None, system_prompt=None, **_):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(
                    completion_text='{"decision": "refuse", "reason": "语气不符"}'
                )
            marker = f"第{self.calls - 1}段改写。"
            self.repairs.append(marker)
            return SimpleNamespace(completion_text=marker)

    provider = _SeqProvider()
    long_text = ("第一段内容。" * 900) + "\n" + ("第二段内容。" * 900)
    response = SimpleNamespace(completion_text=long_text, result_chain=None)

    result = await postprocess_agent_response(_agent_ctx(service, provider), response)
    assert result is not None and result.decision is Decision.REWRITE
    # Oversized replies are repaired segment by segment (no clipped tail).
    assert provider.calls >= 3
    assert response.completion_text == "".join(provider.repairs)
