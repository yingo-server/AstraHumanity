"""Read the ``newhuman`` configuration namespace with safe defaults."""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_NEWHUMAN_SETTINGS: dict[str, Any] = {
    # How the persona reaches the chat window.  "prompt" (default, safe):
    # the whole persona is rendered into the system prompt, exactly like the
    # pre-v2 behaviour.  "memory": A is replayed as prior turns of the same
    # window and the system prompt only carries the stage instruction.
    "chat_context_mode": "prompt",
    "creation": {
        "provider_id": "",
        "timeout_seconds": 60,
    },
    "summary": {
        "provider_id": "",
        "timeout_seconds": 0,
    },
    "postprocess": {
        "enable": False,
        "provider_id": "",
        "timeout_seconds": 20,
        "max_attempts": 2,
        "max_review_segments": 8,
        # Failure policy when the reviewer itself cannot answer (timeout,
        # provider error, unparsable verdict).  Gate G2 is fail-closed: only
        # "refuse" is honoured; the legacy "pass" value is logged and treated
        # as "refuse".
        "on_error": "refuse",
    },
    # Gate G2 (spec v2 §5.3): the LLM review gate uses its own provider list
    # so a generator outage cannot take the reviewer down with it.
    "gate": {
        "llm": {
            "enabled": False,
            "provider_ids": [],
        },
    },
    # Announcement-level kill switch for simulated lines.
    "simulation": {
        "enabled": False,
    },
    "prompts": {
        "base": "",
        "chat_prefix": "",
        "postprocess": "",
        "objective_summary": "",
    },
}


def _merge(base: dict[str, Any], override: Any) -> dict[str, Any]:
    merged = deepcopy(base)
    if not isinstance(override, dict):
        return merged
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict):
            if isinstance(value, dict):
                merged[key] = _merge(current, value)
            else:
                # Non-dict overrides of structured sections are ignored; the
                # built-in defaults keep the expected shape.
                logger.warning(
                    "newhuman settings: ignored non-dict override for section %s",
                    key,
                )
            continue
        merged[key] = deepcopy(value)
    return merged


def newhuman_settings(config: Any) -> dict[str, Any]:
    """Return the merged ``newhuman`` settings for a config/profile object."""
    section = None
    if isinstance(config, dict):
        section = config.get("newhuman")
    else:
        getter = getattr(config, "get", None)
        if callable(getter):
            try:
                section = getter("newhuman")
            except Exception:
                section = None
    return _merge(DEFAULT_NEWHUMAN_SETTINGS, section)


def config_section(config: Any, *path: str, default: Any = None) -> Any:
    """Read a nested config path safely."""
    current = config
    for part in path:
        if isinstance(current, dict):
            current = current.get(part)
        else:
            getter = getattr(current, "get", None)
            if not callable(getter):
                return default
            try:
                current = getter(part)
            except Exception:
                return default
        if current is None:
            return default
    return default if current is None else current


def int_setting(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def bool_setting(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("1", "true", "yes", "on"):
            return True
        if normalized in ("0", "false", "no", "off", ""):
            return False
    return default
