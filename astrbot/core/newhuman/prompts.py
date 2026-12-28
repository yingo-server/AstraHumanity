"""Three static prompt templates of the NewHuman dynamic persona layer.

Every persona is a *conversation context* rather than a static prompt, but the
model still needs three fixed prompts around that context:

1. ``base`` — used when creating/evolving a persona: tells the model that it is
   doing "persona role-play and persona creation".
2. ``chat_prefix`` — prefix used when a chat message arrives: "this is a test of
   your persona, with some group-chat context; reply in the persona you settled
   on".
3. ``postprocess`` — third-person reviewer prompt: judge and clean the candidate
   reply against the objective notes derived from the persona creation dialogue.

All three are configuration: a global default here can be overridden per persona.
"""

from __future__ import annotations

from dataclasses import dataclass

from astrbot.core.persona_defaults import (
    DEFAULT_BASE_PROMPT,
    DEFAULT_CHAT_PREFIX_PROMPT,
    DEFAULT_OBJECTIVE_SUMMARY_PROMPT,
    DEFAULT_POSTPROCESS_PROMPT,
)


@dataclass(frozen=True)
class PromptTemplates:
    """Global defaults for the three static prompts + objective summariser."""

    base: str = DEFAULT_BASE_PROMPT
    chat_prefix: str = DEFAULT_CHAT_PREFIX_PROMPT
    postprocess: str = DEFAULT_POSTPROCESS_PROMPT
    objective_summary: str = DEFAULT_OBJECTIVE_SUMMARY_PROMPT


def resolve_prompt(override: str | None, default: str) -> str:
    """Return the per-persona override when set (non-blank), else ``default``."""
    if override is not None and override.strip():
        return override
    return default
