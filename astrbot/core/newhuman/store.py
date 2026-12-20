"""Storage protocol and an in-memory implementation for the persona layer."""

from __future__ import annotations

import asyncio
import copy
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
    """In-memory store used by tests and as a wiring default.

    Values are copied on the way in and out and guarded by a lock so callers
    can never mutate stored state without calling :meth:`save`.
    """

    def __init__(self) -> None:
        self._items: dict[str, PersonaContext] = {}
        self._lock = asyncio.Lock()

    async def list(self) -> list[PersonaContext]:
        async with self._lock:
            return [copy.deepcopy(v) for v in self._items.values()]

    async def get(self, persona_id: str) -> PersonaContext | None:
        async with self._lock:
            item = self._items.get(persona_id)
            return copy.deepcopy(item) if item is not None else None

    async def save(self, persona: PersonaContext) -> None:
        async with self._lock:
            self._items[persona.persona_id] = copy.deepcopy(persona)

    async def delete(self, persona_id: str) -> None:
        async with self._lock:
            self._items.pop(persona_id, None)
