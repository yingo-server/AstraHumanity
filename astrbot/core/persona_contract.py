"""Backend-neutral persona contract shared by host and backends."""

from __future__ import annotations

DEFAULT_PERSONA_ID = "default"
MAX_REQUIREMENT_CHARS = 4000
MAX_REPLY_CHARS = 8000
MAX_OBJECTIVE_CHARS = 2000

class PersonaNotFoundError(LookupError):
    """Raised when a persona id does not exist."""

class PersonaProviderUnavailableError(RuntimeError):
    """No LLM provider is configured/available for persona conversations."""

__all__ = [
    "DEFAULT_PERSONA_ID",
    "MAX_OBJECTIVE_CHARS",
    "MAX_REPLY_CHARS",
    "MAX_REQUIREMENT_CHARS",
    "PersonaNotFoundError",
    "PersonaProviderUnavailableError",
]
