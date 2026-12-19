"""Render the dynamic persona context into prompts for AstrBot's call sites."""

from __future__ import annotations

from collections.abc import Sequence

from .models import (
    ROLE_USER,
    PersonaContext,
    PersonaMessage,
    PersonaObjective,
)
from .prompts import PromptTemplates, resolve_prompt

USER_LABEL = "用户"
ASSISTANT_LABEL = "人格"


def render_conversation(messages: Sequence[PersonaMessage]) -> str:
    """Render the persona context (A) as plain dialogue lines."""
    lines: list[str] = []
    for message in messages:
        who = USER_LABEL if message.role == ROLE_USER else ASSISTANT_LABEL
        lines.append(f"{who}：{message.content}")
    return "\n".join(lines)


def render_creation_system_prompt(
    persona: PersonaContext, templates: PromptTemplates
) -> str:
    """System prompt for the persona-creation chat (WebUI talk with the persona)."""
    base = resolve_prompt(persona.base_prompt, templates.base).strip()
    parts = [base]
    if persona.messages:
        parts.append("【此前的人格对话】\n" + render_conversation(persona.messages))
    return "\n\n".join(parts)


def render_chat_system_prompt(
    persona: PersonaContext, templates: PromptTemplates
) -> str:
    """System prompt for a role-play chat: base + chat prefix + context (read-only)."""
    base = resolve_prompt(persona.base_prompt, templates.base).strip()
    prefix = resolve_prompt(persona.chat_prefix_prompt, templates.chat_prefix).strip()
    parts = [base, prefix]
    if persona.messages:
        parts.append("【人格上下文】\n" + render_conversation(persona.messages))
    return "\n\n".join(parts)


def render_postprocess_system_prompt(
    persona: PersonaContext, templates: PromptTemplates
) -> str:
    """System prompt for the third-person post-processor."""
    return resolve_prompt(persona.postprocess_prompt, templates.postprocess).strip()


def render_postprocess_user_prompt(
    objectives: Sequence[PersonaObjective],
    candidate: str,
    group_context: str = "",
) -> str:
    """User prompt for the post-processor: objective notes + optional context + candidate."""
    lines: list[str] = []
    if objectives:
        lines.append("【人格要求摘要】")
        for index, objective in enumerate(objectives, start=1):
            lines.append(f"{index}. {objective.text}")
    else:
        lines.append("【人格要求摘要】（无）")
    if group_context:
        lines.append("【群聊上下文】\n" + group_context)
    lines.append("【候选回复】\n" + candidate)
    return "\n\n".join(lines)


def render_objective_summary_user_prompt(
    requirement_text: str, recent_context: str = ""
) -> str:
    """User prompt for the objective-note summariser (one requirement round)."""
    parts: list[str] = []
    if recent_context:
        parts.append("【最近的对话】\n" + recent_context)
    parts.append("【本轮要求】\n" + requirement_text)
    return "\n\n".join(parts)
