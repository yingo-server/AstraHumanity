"""Host-level response guard registry.

Agent runs expose a single, backend-agnostic response pipeline extension
point.  Built-in or plugin persona backends can register a guard to inspect or
rewrite an ``LLMResponse`` before it reaches the user/tool loop.  AstrBot core
itself has no knowledge of any concrete guard implementation.

A guard object provides the following optional methods:

* ``is_active(star_context, event) -> bool`` — whether this guard applies to
  the current run (used when deciding whether streaming deltas are safe).
* ``process_response(agent_context, llm_response) -> "ResponseGuardOutcome"``
  — inspect/rewrite/refuse a candidate response.
* ``process_tool_call(agent_context, llm_response) -> bool`` — inspect text
  attached to a tool-call response; return ``False`` to cancel the tool calls.
"""

from __future__ import annotations

import weakref
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ResponseGuardOutcome:
    """Result returned by a guard's ``process_response`` hook."""

    blocked: bool = False
    reason: str = ""


_RESPONSE_GUARDS: list[Any] = []
_RESPONSE_GUARD_OUTCOMES: weakref.WeakKeyDictionary[Any, ResponseGuardOutcome] = (
    weakref.WeakKeyDictionary()
)
_RESPONSE_GUARD_PROVIDER_KEY = "response_guard_provider"


def register_response_guard(guard: Any) -> None:
    """Register ``guard`` once (by identity) with the agent response pipeline."""
    for existing in _RESPONSE_GUARDS:
        if existing is guard:
            return
    _RESPONSE_GUARDS.append(guard)


def unregister_response_guard(guard: Any) -> None:
    """Remove a previously registered guard (used by tests/backends)."""
    _RESPONSE_GUARDS[:] = [item for item in _RESPONSE_GUARDS if item is not guard]


def _agent_parts(agent_context: Any) -> tuple[Any, Any]:
    """Extract ``(star_context, event)`` from an AstrAgentContext-like object."""
    return getattr(agent_context, "context", None), getattr(
        agent_context, "event", None
    )


def bind_active_provider(agent_context: Any, provider: Any) -> None:
    """Bind the provider used by this agent run for response guards.

    The provider belongs to the per-run ``AstrAgentContext`` rather than the
    shared message event, so concurrent runs for the same event cannot leak
    one run's provider into another.
    """
    if provider is None:
        return
    extra = getattr(agent_context, "extra", None)
    if isinstance(extra, dict):
        extra[_RESPONSE_GUARD_PROVIDER_KEY] = provider
        return
    event = getattr(agent_context, "event", None)
    try:
        if event is not None and hasattr(event, "set_extra"):
            event.set_extra(_RESPONSE_GUARD_PROVIDER_KEY, provider)
    except Exception:
        pass


def get_active_provider(agent_context: Any) -> Any:
    """Return the provider bound to ``agent_context`` by the current run."""
    extra = getattr(agent_context, "extra", None)
    if isinstance(extra, dict):
        provider = extra.get(_RESPONSE_GUARD_PROVIDER_KEY)
        if provider is not None:
            return provider
    event = getattr(agent_context, "event", None)
    try:
        if event is not None and hasattr(event, "get_extra"):
            return event.get_extra(_RESPONSE_GUARD_PROVIDER_KEY)
    except Exception:
        return None
    return None


def _cached_outcome(llm_response: Any) -> ResponseGuardOutcome | None:
    try:
        return _RESPONSE_GUARD_OUTCOMES.get(llm_response)
    except TypeError:
        existing = getattr(llm_response, "_response_guard_outcome", None)
        return existing if isinstance(existing, ResponseGuardOutcome) else None


def _cache_outcome(llm_response: Any, outcome: ResponseGuardOutcome) -> None:
    try:
        _RESPONSE_GUARD_OUTCOMES[llm_response] = outcome
    except TypeError:
        try:
            llm_response._response_guard_outcome = outcome
        except Exception:
            pass


def _guard_is_active(guard: Any, star_context: Any, event: Any) -> bool:
    """Return whether ``guard`` opts into this run (defaults to active)."""
    checker = getattr(guard, "is_active", None)
    if not callable(checker):
        return True
    try:
        return bool(checker(star_context, event))
    except Exception:
        # Broken guards stay fail-closed, matching the response pipeline.
        return True


def requires_buffered_output_for(star_context: Any, event: Any) -> bool:
    """Whether any active guard requires complete responses (no streaming deltas)."""
    for guard in list(_RESPONSE_GUARDS):
        if not _guard_is_active(guard, star_context, event):
            continue
        if callable(getattr(guard, "process_response", None)):
            return True
    return False


def requires_buffered_output(agent_context: Any) -> bool:
    """Convenience wrapper accepting an AstrAgentContext-like object."""
    star_context, event = _agent_parts(agent_context)
    return requires_buffered_output_for(star_context, event)


async def process_response_guards(
    agent_context: Any, llm_response: Any
) -> ResponseGuardOutcome:
    """Run every registered guard on ``llm_response`` once, in registration order."""
    existing = _cached_outcome(llm_response)
    if existing is not None:
        return existing
    star_context, event = _agent_parts(agent_context)
    outcome = ResponseGuardOutcome()
    for guard in list(_RESPONSE_GUARDS):
        if not _guard_is_active(guard, star_context, event):
            continue
        processor = getattr(guard, "process_response", None)
        if not callable(processor):
            continue
        result = await processor(agent_context, llm_response)
        if result is None:
            continue
        if isinstance(result, ResponseGuardOutcome):
            if result.blocked:
                outcome = result
        elif bool(result):
            outcome = ResponseGuardOutcome(blocked=True)
    _cache_outcome(llm_response, outcome)
    return outcome


async def process_tool_call_guards(agent_context: Any, llm_response: Any) -> bool:
    """Run tool-call text guards; return ``False`` when any guard cancels the call."""
    star_context, event = _agent_parts(agent_context)
    for guard in list(_RESPONSE_GUARDS):
        if not _guard_is_active(guard, star_context, event):
            continue
        processor = getattr(guard, "process_tool_call", None)
        if not callable(processor):
            continue
        if not await processor(agent_context, llm_response):
            return False
    return True


def clear_llm_response(llm_response: Any) -> None:
    """Clear user-visible output and chain metadata from an ``LLMResponse``."""
    if getattr(llm_response, "result_chain", None) is not None:
        try:
            llm_response.result_chain = None
        except Exception:
            pass
    if hasattr(llm_response, "completion_text"):
        try:
            llm_response.completion_text = ""
        except Exception:
            pass
    if hasattr(llm_response, "reasoning_content"):
        try:
            llm_response.reasoning_content = None
        except Exception:
            pass
    if hasattr(llm_response, "reasoning_signature"):
        try:
            llm_response.reasoning_signature = None
        except Exception:
            pass


def clear_response_reasoning(event: Any) -> None:
    """Drop reasoning text cached on an event (so refused responses do not leak it)."""
    if event is None:
        return
    try:
        if hasattr(event, "set_extra"):
            event.set_extra("_llm_reasoning_content", None)
    except Exception:
        pass
