"""Post-processor wiring for role-play replies (dynamic persona layer).

Flow (per requirement):

    candidate reply --(LLM: static prompt ③ + objective notes O)-->
    {"decision": "pass" | "rewrite" | "refuse", "text": "..."}

* ``pass``    -> the candidate is sent unchanged;
* ``rewrite`` -> the cleaned ``text`` replaces the candidate;
* ``refuse``  -> nothing is sent (empty text, unless a refusal message is set).

This module is host-agnostic: :func:`run_postprocess` takes an LLM callable and
can be tested without AstrBot; :func:`postprocess_agent_response` is the thin
adapter called from ``MainAgentHooks.on_llm_response``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .postprocess import Decision, PostprocessResult, parse_postprocess_result

logger = logging.getLogger(__name__)

# (system_prompt, user_prompt) -> raw model text
LLMCall = Callable[[str, str], Awaitable[str]]

#: Text sent when the post-processor refuses. Empty = stay silent.
REFUSAL_TEXT = ""


async def run_postprocess(
    service: Any,
    persona_id: str,
    candidate: str,
    llm_call: LLMCall,
    *,
    group_context: str = "",
) -> PostprocessResult:
    """Judge + clean ``candidate`` against persona objective notes (O)."""
    persona = await service.get_persona(persona_id)
    if persona is None:
        return PostprocessResult(Decision.PASS, candidate, "no persona")

    system = service.postprocess_system_prompt(persona)
    prompt = service.postprocess_user_prompt(
        persona, candidate, group_context=group_context
    )
    try:
        raw = await llm_call(system, prompt)
    except Exception:
        logger.warning("newhuman postprocess LLM call failed", exc_info=True)
        # Fail closed: an unavailable reviewer must not release unchecked text.
        return PostprocessResult(
            Decision.REFUSE, "", "postprocess error", parsed=False
        )

    return parse_postprocess_result(raw or "", candidate)


def _apply(result: PostprocessResult, llm_response: Any) -> None:
    """Write the post-processor verdict back onto an AstrBot LLMResponse."""
    if result.decision is Decision.PASS:
        return
    new_text = "" if result.decision is Decision.REFUSE else result.text
    if hasattr(llm_response, "completion_text"):
        llm_response.completion_text = new_text
    # A pre-built result chain would bypass completion_text downstream.
    if getattr(llm_response, "result_chain", None) is not None:
        try:
            llm_response.result_chain = None
        except Exception:  # pragma: no cover - defensive
            logger.debug("could not clear result_chain", exc_info=True)


async def postprocess_agent_response(agent_ctx: Any, llm_response: Any) -> PostprocessResult | None:
    """Hook entry: post-process one LLM response for the active persona.

    ``agent_ctx`` is an ``AstrAgentContext`` (``.context`` = star Context,
    ``.event`` = AstrMessageEvent).  Skipped silently when the persona manager
    is not the dynamic persona layer.
    """
    star_ctx = getattr(agent_ctx, "context", None)
    event = getattr(agent_ctx, "event", None)
    persona_mgr = getattr(star_ctx, "persona_manager", None)
    service = getattr(persona_mgr, "service", None)
    if service is None or event is None:
        return None

    candidate = getattr(llm_response, "completion_text", "") or ""
    if not candidate.strip():
        return None

    umo = getattr(event, "unified_msg_origin", "") or ""
    try:
        platform_name = event.get_platform_name() if hasattr(event, "get_platform_name") else ""
        persona_id, _persona, _special = await persona_mgr.resolve_selected_persona(
            umo=umo, platform_name=platform_name
        )
    except Exception:
        logger.warning("newhuman postprocess: persona resolution failed", exc_info=True)
        return None
    if not persona_id:
        return None

    try:
        provider = await star_ctx.get_using_provider_async(umo)
    except Exception:
        logger.warning("newhuman postprocess: provider lookup failed", exc_info=True)
        return None
    if provider is None:
        return None

    async def llm_call(system: str, prompt: str) -> str:
        response = await provider.text_chat(prompt=prompt, system_prompt=system)
        return getattr(response, "completion_text", "") or ""

    result = await run_postprocess(service, persona_id, candidate, llm_call)
    _apply(result, llm_response)
    if result.decision is not Decision.PASS:
        logger.info(
            "newhuman postprocess: persona=%s decision=%s reason=%s",
            persona_id,
            result.decision.value,
            result.reason,
        )
    return result
