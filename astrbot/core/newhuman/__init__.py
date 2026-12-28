"""NewHuman dynamic persona layer for AstraHumanity.

A persona is no longer a static prompt stored in ``personas``; it is a
*conversation context* (A) plus objective notes (O) that summarise each
requirement round for the third-person post-processor.  Three static prompt
templates (base / chat prefix / post-process) frame the model at each stage.

Public API
----------
* :class:`PersonaContext`, :class:`PersonaMessage`, :class:`PersonaObjective`
* :class:`PersonaContextService` — CRUD, requirement rounds, prompt rendering
* :class:`PersonaStore`, :class:`InMemoryPersonaStore`
* :class:`PromptTemplates`, :func:`resolve_prompt`
* :class:`Decision`, :class:`PostprocessResult`, :func:`parse_postprocess_result`
"""

from __future__ import annotations

from . import brand
from .brand import LICENSE as BRAND_LICENSE
from .brand import NAME as BRAND_NAME
from .brand import REPO_URL as BRAND_REPO_URL
from .brand import TAGLINE as BRAND_TAGLINE
from .brand import dashboard_title
from .models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    PersonaContext,
    PersonaMessage,
    PersonaObjective,
)
from .postprocess import Decision, PostprocessResult, parse_postprocess_result
from .prompts import (
    DEFAULT_BASE_PROMPT,
    DEFAULT_CHAT_PREFIX_PROMPT,
    DEFAULT_OBJECTIVE_SUMMARY_PROMPT,
    DEFAULT_POSTPROCESS_PROMPT,
    PromptTemplates,
    resolve_prompt,
)
from .render import (
    render_chat_system_prompt,
    render_conversation,
    render_creation_system_prompt,
    render_objective_summary_user_prompt,
    render_postprocess_system_prompt,
    render_postprocess_user_prompt,
)
from .service import (
    DEFAULT_PERSONA_ID,
    PersonaContextService,
    PersonaNotFoundError,
)
from .store import InMemoryPersonaStore, PersonaStore

__all__ = [
    "DEFAULT_BASE_PROMPT",
    "DEFAULT_CHAT_PREFIX_PROMPT",
    "DEFAULT_OBJECTIVE_SUMMARY_PROMPT",
    "DEFAULT_PERSONA_ID",
    "DEFAULT_POSTPROCESS_PROMPT",
    "ROLE_ASSISTANT",
    "ROLE_USER",
    "Decision",
    "InMemoryPersonaStore",
    "PersonaContext",
    "PersonaContextService",
    "PersonaMessage",
    "PersonaNotFoundError",
    "PersonaObjective",
    "PersonaStore",
    "PostprocessResult",
    "PromptTemplates",
    "parse_postprocess_result",
    "render_chat_system_prompt",
    "render_conversation",
    "render_creation_system_prompt",
    "render_objective_summary_user_prompt",
    "render_postprocess_system_prompt",
    "render_postprocess_user_prompt",
    "resolve_prompt",
    "BRAND_LICENSE",
    "BRAND_NAME",
    "BRAND_REPO_URL",
    "BRAND_TAGLINE",
    "brand",
    "dashboard_title",
]
