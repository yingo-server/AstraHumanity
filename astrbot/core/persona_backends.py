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

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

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
    selects the upstream static-table manager.  Invalid values are logged and
    fall back to the default backend rather than aborting host startup.
    """
    key = str(backend).strip().lower() if backend else "newhuman"
    factory = _PERSONA_BACKENDS.get(key)
    if factory is None and key not in _BUILTIN_PERSONA_BACKENDS:
        logger.error(
            "Unknown persona_backend %r; available: %s. Falling back to 'newhuman'.",
            backend,
            ", ".join(available_persona_backends()),
        )
        key = "newhuman"
        factory = _PERSONA_BACKENDS.get(key)
    if factory is None:
        if key == "newhuman":
            from astrbot.core.newhuman.backend import build_newhuman_persona_manager

            factory = build_newhuman_persona_manager
        elif key == "legacy":
            factory = _build_legacy_persona_manager
    if factory is None:
        raise ValueError(f"Persona backend {key!r} has no registered factory")
    return factory(db_helper=db_helper, acm=acm)


def _build_legacy_persona_manager(*, db_helper: Any, acm: Any) -> Any:
    from astrbot.core.persona_mgr import PersonaManager

    return PersonaManager(db_helper, acm)
