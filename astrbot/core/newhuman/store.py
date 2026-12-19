"""Storage protocol and an in-memory implementation for the persona layer."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import PersonaContext


@runtime_checkable
class PersonaStore(Protocol):
    """Persistence boundary of the dynamic persona layer."""

    async def list(self) -> list[PersonaContext]:
        """Return every persona ordered by insertion."""
        ...

    async def get(self, persona_id: str) -> PersonaContext | None:
        """Return one persona or None."""
        ...

    async def save(self, persona: PersonaContext) -> None:
        """Insert or replace one persona."""
        ...

    async def delete(self, persona_id: str) -> None:
        """Remove one persona (no-op when missing)."""
        ...


class InMemoryPersonaStore:
    """In-memory store used by tests and as a wiring default."""

    def __init__(self) -> None:
        self._items: dict[str, PersonaContext] = {}

    async def list(self) -> list[PersonaContext]:
        return list(self._items.values())

    async def get(self, persona_id: str) -> PersonaContext | None:
        return self._items.get(persona_id)

    async def save(self, persona: PersonaContext) -> None:
        self._items[persona.persona_id] = persona

    async def delete(self, persona_id: str) -> None:
        self._items.pop(persona_id, None)
