"""Use-cases over the dynamic persona layer (storage-agnostic).

The service owns the person-context rules:

* a persona is a conversation context (A) plus objective notes (O);
* talking to the persona appends the user's requirement (and optionally the
  persona's reply) to A, then records one objective note for that round;
* chat (role-play) only *reads* A to build the system prompt;
* the post-processor reads O (never A) to judge and clean a candidate reply.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from .models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    PersonaContext,
    PersonaMessage,
    PersonaObjective,
)
from .prompts import PromptTemplates
from .render import (
    render_chat_system_prompt,
    render_creation_system_prompt,
    render_postprocess_system_prompt,
    render_postprocess_user_prompt,
)
from .store import PersonaStore

DEFAULT_PERSONA_ID = "default"
"""Reserved id of the built-in default persona (mirrors AstrBot's contract)."""

# Summarises one requirement round into an objective third-person note.
ObjectiveSummarizer = Callable[[PersonaContext, str], Awaitable[str]]


def now_iso() -> str:
    """UTC timestamp in ISO-8601 format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class PersonaNotFoundError(LookupError):
    """Raised when a persona id does not exist."""


class PersonaContextService:
    """Persona use-cases: CRUD, requirement rounds, prompt rendering."""

    def __init__(
        self,
        store: PersonaStore,
        templates: PromptTemplates | None = None,
        summarizer: ObjectiveSummarizer | None = None,
    ) -> None:
        self.store = store
        self.templates = templates or PromptTemplates()
        self.summarizer = summarizer

    # ---- queries ---------------------------------------------------------

    async def list_personas(self) -> list[PersonaContext]:
        return await self.store.list()

    async def get_persona(self, persona_id: str) -> PersonaContext | None:
        return await self.store.get(persona_id)

    async def require_persona(self, persona_id: str) -> PersonaContext:
        persona = await self.store.get(persona_id)
        if persona is None:
            raise PersonaNotFoundError(persona_id)
        return persona

    # ---- mutations -------------------------------------------------------

    async def ensure_default(self) -> PersonaContext:
        """Make sure the built-in default persona exists."""
        persona = await self.store.get(DEFAULT_PERSONA_ID)
        if persona is None:
            persona = await self.create_persona(DEFAULT_PERSONA_ID, name=DEFAULT_PERSONA_ID)
        return persona

    async def create_persona(self, persona_id: str, name: str = "") -> PersonaContext:
        if await self.store.get(persona_id) is not None:
            raise ValueError(f"Persona {persona_id!r} already exists.")
        stamp = now_iso()
        persona = PersonaContext(
            persona_id=persona_id,
            name=name or persona_id,
            created_at=stamp,
            updated_at=stamp,
        )
        await self.store.save(persona)
        return persona

    async def delete_persona(self, persona_id: str) -> None:
        if persona_id == DEFAULT_PERSONA_ID:
            raise ValueError("The default persona cannot be deleted.")
        if await self.store.get(persona_id) is None:
            raise PersonaNotFoundError(persona_id)
        await self.store.delete(persona_id)

    async def update_persona(
        self,
        persona_id: str,
        *,
        name: str | None = None,
        base_prompt: str | None = None,
        chat_prefix_prompt: str | None = None,
        postprocess_prompt: str | None = None,
    ) -> PersonaContext:
        """Update metadata / per-persona prompt overrides."""
        persona = await self.require_persona(persona_id)
        if name is not None:
            persona.name = name
        if base_prompt is not None:
            persona.base_prompt = base_prompt or None
        if chat_prefix_prompt is not None:
            persona.chat_prefix_prompt = chat_prefix_prompt or None
        if postprocess_prompt is not None:
            persona.postprocess_prompt = postprocess_prompt or None
        persona.updated_at = now_iso()
        await self.store.save(persona)
        return persona

    async def append_requirement(
        self,
        persona_id: str,
        requirement_text: str,
        *,
        reply_text: str | None = None,
        objective_text: str | None = None,
    ) -> tuple[PersonaContext, PersonaObjective]:
        """Add one requirement round to the persona's main context (A).

        The operator's requirement (and optionally the persona's reply) is
        appended to A, then one objective note (O) is recorded for this round:
        ``objective_text`` when given, otherwise produced by the configured
        summarizer.  O is stored next to A but never enters A.
        """
        persona = await self.require_persona(persona_id)
        stamp = now_iso()

        persona.messages.append(
            PersonaMessage(
                role=ROLE_USER,
                content=requirement_text,
                seq=persona.next_message_seq(),
                created_at=stamp,
            )
        )
        if reply_text:
            persona.messages.append(
                PersonaMessage(
                    role=ROLE_ASSISTANT,
                    content=reply_text,
                    seq=persona.next_message_seq(),
                    created_at=stamp,
                )
            )

        if objective_text is None and self.summarizer is not None:
            objective_text = await self.summarizer(persona, requirement_text)
        if objective_text is None:
            objective_text = requirement_text

        objective = PersonaObjective(
            text=objective_text,
            round_index=len(persona.objectives) + 1,
            seq=persona.next_objective_seq(),
            created_at=stamp,
        )
        persona.objectives.append(objective)
        persona.updated_at = stamp
        await self.store.save(persona)
        return persona, objective

    # ---- prompt rendering ------------------------------------------------

    def creation_system_prompt(self, persona: PersonaContext) -> str:
        return render_creation_system_prompt(persona, self.templates)

    def chat_system_prompt(self, persona: PersonaContext) -> str:
        return render_chat_system_prompt(persona, self.templates)

    def postprocess_system_prompt(self, persona: PersonaContext) -> str:
        return render_postprocess_system_prompt(persona, self.templates)

    def postprocess_user_prompt(
        self,
        persona: PersonaContext,
        candidate: str,
        group_context: str = "",
    ) -> str:
        return render_postprocess_user_prompt(
            persona.objectives, candidate, group_context=group_context
        )
