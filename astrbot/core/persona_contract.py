"""Backend-neutral persona contract shared by host and backends."""

from __future__ import annotations

from typing import Any, Protocol

DEFAULT_PERSONA_ID = "default"
MAX_REQUIREMENT_CHARS = 4000
MAX_REPLY_CHARS = 8000
MAX_OBJECTIVE_CHARS = 2000


class PersonaNotFoundError(LookupError):
    """Raised when a persona id does not exist."""


class PersonaAlreadyExistsError(ValueError):
    """Raised when creating a persona whose id is already taken."""


class PersonaProviderUnavailableError(RuntimeError):
    """No LLM provider is configured/available for persona conversations."""


__all__ = [
    "DEFAULT_PERSONA_ID",
    "MAX_OBJECTIVE_CHARS",
    "MAX_REPLY_CHARS",
    "MAX_REQUIREMENT_CHARS",
    "PersonaAlreadyExistsError",
    "PersonaManagerProtocol",
    "PersonaNotFoundError",
    "PersonaProviderUnavailableError",
]


class PersonaManagerProtocol(Protocol):
    """Minimum persona-manager surface consumed by the host runtime."""

    async def initialize(self) -> None: ...

    async def get_persona(self, persona_id: str) -> Any: ...

    async def get_all_personas(self) -> list[Any]: ...

    def get_persona_v3_by_id(self, persona_id: str) -> Any: ...

    async def get_default_persona_v3(self, umo: str | None = None) -> Any: ...

    async def resolve_selected_persona(self, **kwargs: Any) -> Any: ...

    async def create_persona(self, *args: Any, **kwargs: Any) -> Any: ...

    async def update_persona(self, *args: Any, **kwargs: Any) -> Any: ...

    async def delete_persona(self, *args: Any, **kwargs: Any) -> Any: ...
