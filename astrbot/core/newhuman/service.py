"""Use-cases over the dynamic persona layer (storage-agnostic).

The service owns the person-context rules:

* a persona is a conversation context (A) plus objective notes (O);
* talking to the persona appends the user's requirement (and optionally the
  persona's reply) to A, then records one objective note for that round;
* chat (role-play) only *reads* A to build the system prompt;
* the post-processor reads O (never A) to judge and clean a candidate reply.

All mutations are serialised with one service-level lock and computed before
anything is written, so a failing summariser cannot leave A and O out of step.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from astrbot.core.persona_contract import (
    DEFAULT_PERSONA_ID,
    MAX_OBJECTIVE_CHARS,
    MAX_REPLY_CHARS,
    MAX_REQUIREMENT_CHARS,
    PersonaAlreadyExistsError,
    PersonaNotFoundError,
)

from ._log import get_logger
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

logger = get_logger(__name__)

# Summarises one requirement round into an objective third-person note.
ObjectiveSummarizer = Callable[[PersonaContext, str], Awaitable[str]]


def now_iso() -> str:
    """UTC timestamp in ISO-8601 format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def fallback_objective(requirement_text: str, limit: int = 200) -> str:
    """Explicitly-marked note used when no model summary is available.

    Never copies the raw requirement silently: the text is collapsed,
    truncated and prefixed so a reviewer can tell it was not summarised.
    """
    text = " ".join(str(requirement_text or "").split())
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return f"（未生成摘要）{text}"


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
        self._lock = asyncio.Lock()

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

    async def _create_locked(
        self,
        persona_id: str,
        name: str = "",
        extra: dict[str, Any] | None = None,
        base_prompt: str | None = None,
    ) -> PersonaContext:
        if not isinstance(persona_id, str):
            raise ValueError("persona_id must be a string")
        persona_id = persona_id.strip()
        if not persona_id:
            raise ValueError("persona_id must not be empty")
        if len(persona_id) > 128:
            raise ValueError("persona_id is too long")
        if await self.store.get(persona_id) is not None:
            raise PersonaAlreadyExistsError(f"Persona {persona_id!r} already exists.")
        stamp = now_iso()
        persona = PersonaContext(
            persona_id=persona_id,
            name=name or persona_id,
            base_prompt=base_prompt or None,
            created_at=stamp,
            updated_at=stamp,
            extra=dict(extra or {}),
        )
        await self.store.create(persona)
        return persona

    async def ensure_default(self) -> PersonaContext:
        """Make sure the built-in default persona exists (race-safe)."""
        async with self._lock:
            persona = await self.store.get(DEFAULT_PERSONA_ID)
            if persona is None:
                try:
                    return await self._create_locked(
                        DEFAULT_PERSONA_ID, name=DEFAULT_PERSONA_ID
                    )
                except ValueError:
                    persona = await self.store.get(DEFAULT_PERSONA_ID)
                    if persona is None:
                        raise
            return persona

    async def create_persona(
        self,
        persona_id: str,
        name: str = "",
        extra: dict[str, Any] | None = None,
        base_prompt: str | None = None,
    ) -> PersonaContext:
        async with self._lock:
            return await self._create_locked(
                persona_id, name=name, extra=extra, base_prompt=base_prompt
            )

    async def delete_persona(self, persona_id: str) -> None:
        if persona_id == DEFAULT_PERSONA_ID:
            raise ValueError("The default persona cannot be deleted.")
        async with self._lock:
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
        extra: dict[str, Any] | None = None,
    ) -> PersonaContext:
        """Update metadata / per-persona prompt overrides / legacy extra attrs."""
        async with self._lock:
            await self.require_persona(persona_id)
            clear_base = base_prompt is not None and not base_prompt
            clear_prefix = chat_prefix_prompt is not None and not chat_prefix_prompt
            clear_post = postprocess_prompt is not None and not postprocess_prompt
            updater = getattr(self.store, "update_metadata", None)
            if callable(updater):
                await updater(
                    persona_id,
                    name=name,
                    base_prompt=None if clear_base else base_prompt,
                    clear_base_prompt=clear_base,
                    chat_prefix_prompt=None if clear_prefix else chat_prefix_prompt,
                    clear_chat_prefix_prompt=clear_prefix,
                    postprocess_prompt=None if clear_post else postprocess_prompt,
                    clear_postprocess_prompt=clear_post,
                    extra=extra,
                )
            else:
                persona = await self.require_persona(persona_id)
                if name is not None:
                    persona.name = name
                if base_prompt is not None:
                    persona.base_prompt = base_prompt or None
                if chat_prefix_prompt is not None:
                    persona.chat_prefix_prompt = chat_prefix_prompt or None
                if postprocess_prompt is not None:
                    persona.postprocess_prompt = postprocess_prompt or None
                if extra:
                    persona.extra.update(extra)
                persona.updated_at = now_iso()
                await self.store.save(persona)
            return await self.require_persona(persona_id)

    async def replace_context(
        self,
        persona_id: str,
        *,
        messages: list[dict] | None = None,
        objectives: list[dict] | None = None,
    ) -> PersonaContext:
        """Replace A/O from an imported persona (used only by import flows)."""
        async with self._lock:
            persona = await self.require_persona(persona_id)
            if messages is not None:
                clean_messages: list[PersonaMessage] = []
                for index, item in enumerate(messages):
                    if not isinstance(item, dict):
                        continue
                    role = str(item.get("role") or ROLE_USER)
                    if role == "persona":
                        role = "assistant"
                    if role not in (ROLE_USER, "assistant"):
                        role = ROLE_USER
                    content = str(item.get("content") or "")
                    if not content:
                        continue
                    try:
                        seq = int(item.get("seq") or index + 1)
                    except (TypeError, ValueError):
                        seq = index + 1
                    clean_messages.append(
                        PersonaMessage(
                            role=role,
                            content=content,
                            seq=seq,
                            created_at=str(item.get("created_at") or now_iso()),
                        )
                    )
                persona.messages = clean_messages
            if objectives is not None:
                clean_objectives: list[PersonaObjective] = []
                for index, item in enumerate(objectives):
                    if isinstance(item, str):
                        text = item
                        round_index = index + 1
                        seq = index + 1
                        created_at = now_iso()
                    elif isinstance(item, dict):
                        text = str(item.get("text") or "")
                        try:
                            round_index = int(item.get("round_index") or index + 1)
                        except (TypeError, ValueError):
                            round_index = index + 1
                        try:
                            seq = int(item.get("seq") or index + 1)
                        except (TypeError, ValueError):
                            seq = index + 1
                        created_at = str(item.get("created_at") or now_iso())
                    else:
                        continue
                    if not text:
                        continue
                    clean_objectives.append(
                        PersonaObjective(
                            text=text,
                            round_index=round_index,
                            seq=seq,
                            created_at=created_at,
                        )
                    )
                persona.objectives = clean_objectives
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

        The requirement (and optionally the persona's reply) is appended to A,
        and one objective note (O) is recorded for this round.  The note is
        resolved (via ``objective_text`` or the summariser) **before** the
        persona is modified, so a failing summariser never leaves a round
        without its note; a missing summary degrades to an explicitly marked
        truncated note instead of copying the raw requirement as O.
        """
        if not isinstance(requirement_text, str):
            raise ValueError("requirement_text must be a string")
        requirement_text = requirement_text.strip()
        if not requirement_text:
            raise ValueError("requirement_text must not be empty")
        if len(requirement_text) > MAX_REQUIREMENT_CHARS:
            raise ValueError(
                f"requirement_text exceeds {MAX_REQUIREMENT_CHARS} characters"
            )
        if reply_text is not None:
            if not isinstance(reply_text, str):
                raise ValueError("reply_text must be a string")
            reply_text = reply_text.strip() or None
            if reply_text and len(reply_text) > MAX_REPLY_CHARS:
                reply_text = reply_text[:MAX_REPLY_CHARS].rstrip() + "…"
        if objective_text is not None and not isinstance(objective_text, str):
            raise ValueError("objective_text must be a string")

        # Summarise outside the lock: a summariser callback may call back into
        # this service (asyncio.Lock is not re-entrant).
        resolved = objective_text
        if resolved is None and self.summarizer is not None:
            summarise_for = await self.require_persona(persona_id)
            try:
                resolved = await self.summarizer(summarise_for, requirement_text)
            except Exception:
                logger.warning("newhuman objective summariser failed", exc_info=True)
                resolved = None
        if not isinstance(resolved, str):
            if resolved is not None:
                logger.warning(
                    "newhuman objective summariser returned non-text; falling back"
                )
            resolved = ""
        resolved = resolved.strip()
        if len(resolved) > MAX_OBJECTIVE_CHARS:
            resolved = resolved[:MAX_OBJECTIVE_CHARS].rstrip() + "…"
        if not resolved:
            resolved = fallback_objective(requirement_text)

        async with self._lock:
            persona = await self.require_persona(persona_id)

            stamp = now_iso()
            new_messages: list[PersonaMessage] = [
                PersonaMessage(
                    role=ROLE_USER,
                    content=requirement_text,
                    seq=persona.next_message_seq(),
                    created_at=stamp,
                )
            ]
            if reply_text:
                new_messages.append(
                    PersonaMessage(
                        role=ROLE_ASSISTANT,
                        content=reply_text,
                        seq=persona.next_message_seq() + 1,
                        created_at=stamp,
                    )
                )
            objective = PersonaObjective(
                text=resolved,
                round_index=len(persona.objectives) + 1,
                seq=persona.next_objective_seq(),
                created_at=stamp,
            )

            persona.messages.extend(new_messages)
            persona.objectives.append(objective)
            persona.updated_at = stamp
            await self.store.save(persona)
            return persona, objective

    # ---- prompt rendering ------------------------------------------------

    def creation_system_prompt(self, persona: PersonaContext, templates=None) -> str:
        return render_creation_system_prompt(persona, templates or self.templates)

    def chat_system_prompt(self, persona: PersonaContext, templates=None) -> str:
        return render_chat_system_prompt(persona, templates or self.templates)

    def postprocess_system_prompt(self, persona: PersonaContext, templates=None) -> str:
        return render_postprocess_system_prompt(persona, templates or self.templates)

    def objective_summary_prompt(self, templates=None) -> str:
        return (templates or self.templates).objective_summary

    def postprocess_user_prompt(
        self,
        persona: PersonaContext,
        candidate: str,
        group_context: str = "",
    ) -> str:
        return render_postprocess_user_prompt(
            persona.objectives, candidate, group_context=group_context
        )
