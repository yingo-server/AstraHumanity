"""Persona-manager backend registry.

AstrBot's agent runtime talks to ``context.persona_manager`` through a small,
stable surface (``get_persona`` / ``resolve_selected_persona`` /
``personas_v3`` / folders ...).  The default implementation is the legacy
static ``astrbot.core.persona_mgr.PersonaManager``; additional persona
backends (such as the dynamic context/objective layer) register a factory
under a backend name and are selected via the top-level ``persona_backend``
configuration key.

Keeping construction behind this registry means ``core_lifecycle`` does not
need to know about storage, prompt templates or any particular persona module.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_BUILTIN_PERSONA_BACKENDS = ("legacy", "newhuman")
_PERSONA_BACKENDS: dict[str, Callable[..., Any]] = {}


def register_persona_backend(name: str, factory: Callable[..., Any]) -> None:
    """Register a persona manager factory under ``name``.

    Args:
        name: Configuration value for ``persona_backend``.
        factory: Callable accepting keyword arguments ``db_helper`` and
            ``acm`` and returning a persona manager instance.
    """
    key = str(name).strip().lower()
    if not key:
        raise ValueError("Persona backend name must not be empty")
    _PERSONA_BACKENDS[key] = factory


def available_persona_backends() -> tuple[str, ...]:
    """Return built-in and plugin-registered persona backend names."""
    return tuple(sorted(set(_BUILTIN_PERSONA_BACKENDS) | set(_PERSONA_BACKENDS)))


def create_persona_manager(
    backend: str | None,
    *,
    db_helper: Any,
    acm: Any,
) -> Any:
    """Create the configured persona manager instance.

    ``None``/empty selects the dynamic persona layer for this fork.  ``legacy``
    selects the upstream static-table manager; unknown names raise ValueError
    instead of silently falling back so configuration mistakes are visible.
    """
    key = (backend or "newhuman").strip().lower()
    factory = _PERSONA_BACKENDS.get(key)
    if factory is None:
        if key == "newhuman":
            from astrbot.core.newhuman.backend import build_newhuman_persona_manager

            factory = build_newhuman_persona_manager
        elif key == "legacy":
            factory = _build_legacy_persona_manager
        else:
            raise ValueError(
                f"Unknown persona_backend {key!r}; available: "
                f"{', '.join(available_persona_backends())}"
            )
    return factory(db_helper=db_helper, acm=acm)


def _build_legacy_persona_manager(*, db_helper: Any, acm: Any) -> Any:
    from astrbot.core.persona_mgr import PersonaManager

    return PersonaManager(db_helper, acm)
