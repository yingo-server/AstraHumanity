"""Persona-creation conversation helpers (dynamic persona layer).

In the WebUI the operator talks *with* a persona ("客户端对话"): each message is
a requirement about how the persona should behave.  One round does:

1. the persona replies to the requirement (role-play, reading context A);
2. the model summarises the requirement into one short objective third-person
   note (O) that is later used by the post-processor;
3. the requirement + reply are appended to context A and the note to O
   (via ``PersonaContextService.append_requirement``).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from ._log import get_logger
from .models import PersonaContext, PersonaObjective
from .prompts import DEFAULT_OBJECTIVE_SUMMARY_PROMPT
from .render import render_objective_summary_user_prompt
from .service import fallback_objective

logger = get_logger(__name__)

# (system_prompt, user_prompt) -> raw model text
LLMCall = Callable[[str, str], Awaitable[str]]


class PersonaConversationError(RuntimeError):
    """Raised when a persona-creation round cannot be completed."""


async def summarize_objective(
    requirement_text: str,
    llm_call: LLMCall,
    *,
    recent_context: str = "",
    system_prompt: str | None = None,
) -> str:
    """One objective third-person note (O) for one requirement round.

    Raises :class:`PersonaConversationError` when the model call fails or the
    answer is blank -- the caller must abort the round instead of writing a
    placeholder note.
    """
    prompt = render_objective_summary_user_prompt(requirement_text, recent_context)
    try:
        raw = await llm_call(
            system_prompt or DEFAULT_OBJECTIVE_SUMMARY_PROMPT, prompt
        )
    except Exception as exc:
        logger.warning("newhuman objective summary failed", exc_info=True)
        raise PersonaConversationError("objective summary failed") from exc
    text = (raw or "").strip()
    if not text:
        raise PersonaConversationError("objective summary is empty")
    return text


async def generate_persona_reply(
    service: Any,
    persona: PersonaContext,
    requirement_text: str,
    llm_call: LLMCall,
    *,
    templates: Any = None,
) -> str:
    """The persona's in-conversation reply to the operator's requirement."""
    system = service.creation_system_prompt(persona, templates=templates)
    try:
        raw = await llm_call(system, requirement_text)
    except Exception as exc:
        logger.warning("newhuman persona reply failed", exc_info=True)
        raise PersonaConversationError("persona reply failed") from exc
    text = (raw or "").strip()
    if not text:
        raise PersonaConversationError("persona reply is empty")
    return text


def _recent_context(persona: PersonaContext, limit: int = 6) -> str:
    tail = persona.messages[-limit:]
    lines = []
    for message in tail:
        speaker = "管理员" if message.role == "user" else "人格"
        lines.append(f"{speaker}：{message.content}")
    return "\n".join(lines)


async def append_requirement_round(
    service: Any,
    persona_id: str,
    requirement_text: str,
    llm_call: LLMCall,
    *,
    summary_llm_call: LLMCall | None = None,
    templates: Any = None,
) -> tuple[PersonaContext, PersonaObjective]:
    """Run one persona-creation round: reply + objective note + persist A/O."""
    persona = await service.require_persona(persona_id)
    recent = _recent_context(persona)

    reply = await generate_persona_reply(
        service, persona, requirement_text, llm_call, templates=templates
    )
    summary_system = (
        service.objective_summary_prompt(templates=templates)
        if hasattr(service, "objective_summary_prompt")
        else None
    )
    objective = await summarize_objective(
        requirement_text,
        summary_llm_call or llm_call,
        recent_context=recent,
        system_prompt=summary_system,
    )
    return await service.append_requirement(
        persona_id,
        requirement_text,
        reply_text=reply or None,
        objective_text=objective,
    )
