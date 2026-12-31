"""Host-level response-guard context bindings and result caching."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.astr_agent_runtime.response_guard import (
    ResponseGuardOutcome,
    bind_active_provider,
    get_active_provider,
    process_response_guards,
    register_response_guard,
    unregister_response_guard,
)

pytestmark = pytest.mark.asyncio


async def test_active_provider_is_scoped_to_agent_context() -> None:
    provider = object()
    shared_event = SimpleNamespace(extra={})
    first = SimpleNamespace(extra={}, event=shared_event)
    second = SimpleNamespace(extra={}, event=shared_event)

    bind_active_provider(first, provider)

    assert get_active_provider(first) is provider
    assert get_active_provider(second) is None
    assert "response_guard_provider" not in shared_event.extra


async def test_active_provider_falls_back_to_event_extra() -> None:
    provider = object()
    event = SimpleNamespace(
        extra={"response_guard_provider": provider},
        get_extra=lambda key: event_extra.get(key),
    )
    event_extra = {"response_guard_provider": provider}
    context = SimpleNamespace(event=event)

    assert get_active_provider(context) is provider


async def test_guard_outcome_does_not_mutate_response_attributes() -> None:
    calls: list[str] = []

    class Guard:
        async def process_response(self, agent_context, llm_response):
            calls.append(llm_response.role)
            return ResponseGuardOutcome(blocked=True, reason="blocked")

    guard = Guard()
    register_response_guard(guard)
    try:
        context = SimpleNamespace(context=None, event=None)

        class Response:
            role = "assistant"

        response = Response()
        first = await process_response_guards(context, response)
        second = await process_response_guards(context, response)

        assert first.blocked is True
        assert second is first
        assert calls == ["assistant"]
        assert "_response_guard_outcome" not in vars(response)
    finally:
        unregister_response_guard(guard)
