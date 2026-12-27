"""Validation and merging for provider custom request configuration.

Provider sources may define shared ``custom_headers`` / ``custom_extra_body``
values, while individual models may refine those mappings.  These helpers keep
both layers compatible with existing configurations while providing one
canonical place for validation and case-insensitive HTTP header merging.
"""

from __future__ import annotations

import copy
import json
from typing import Any

CUSTOM_HEADERS_FIELD = "custom_headers"
CUSTOM_EXTRA_BODY_FIELD = "custom_extra_body"


class ProviderCustomConfigError(ValueError):
    """Raised when provider custom request configuration is malformed."""


def _normalize_header_name(name: object) -> str:
    text = str(name).strip()
    if not text:
        raise ProviderCustomConfigError("custom_headers contains an empty header name")
    if any(ch in text for ch in "\r\n:"):
        raise ProviderCustomConfigError(
            f"custom_headers contains an invalid header name: {text!r}"
        )
    return text


def _normalize_header_value(name: str, value: object) -> str:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        raise ProviderCustomConfigError(
            f"custom_headers[{name!r}] must be a scalar value"
        )
    text = str(value)
    if "\r" in text or "\n" in text:
        raise ProviderCustomConfigError(
            f"custom_headers[{name!r}] contains a newline character"
        )
    return text


def normalize_custom_headers(value: Any) -> dict[str, str]:
    """Validate and normalize custom HTTP headers.

    Args:
        value: Raw ``custom_headers`` configuration value.

    Returns:
        Header name/value mapping with scalar values converted to strings.

    Raises:
        ProviderCustomConfigError: If the mapping or one of its entries is invalid.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ProviderCustomConfigError("custom_headers must be a JSON object")
    normalized: dict[str, str] = {}
    lower_index: dict[str, str] = {}
    for raw_name, raw_value in value.items():
        name = _normalize_header_name(raw_name)
        text = _normalize_header_value(name, raw_value)
        lower = name.lower()
        previous = lower_index.get(lower)
        if previous is not None and previous != name:
            normalized.pop(previous, None)
        normalized[name] = text
        lower_index[lower] = name
    return normalized


def normalize_custom_extra_body(value: Any) -> dict[str, Any]:
    """Validate and copy custom request body parameters.

    Args:
        value: Raw ``custom_extra_body`` configuration value.

    Returns:
        JSON-serializable dictionary of extra request parameters.

    Raises:
        ProviderCustomConfigError: If the value is not a JSON object.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ProviderCustomConfigError("custom_extra_body must be a JSON object")
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ProviderCustomConfigError(
            "custom_extra_body must contain only JSON-serializable values"
        ) from exc
    return copy.deepcopy(value)


def apply_provider_custom_config(config: dict[str, Any]) -> dict[str, Any]:
    """Normalize present custom fields in a provider/source configuration.

    Absent fields are left absent so existing serialized configurations are not
    altered unless they actually use custom request options.

    Args:
        config: Provider or provider-source configuration mapping.

    Returns:
        The same mapping with normalized custom fields.
    """
    if CUSTOM_HEADERS_FIELD in config:
        config[CUSTOM_HEADERS_FIELD] = normalize_custom_headers(
            config[CUSTOM_HEADERS_FIELD]
        )
    if CUSTOM_EXTRA_BODY_FIELD in config:
        config[CUSTOM_EXTRA_BODY_FIELD] = normalize_custom_extra_body(
            config[CUSTOM_EXTRA_BODY_FIELD]
        )
    return config


def merge_custom_headers(base: Any, override: Any) -> Any:
    """Merge custom headers with override precedence and header-case identity.

    Args:
        base: Lower-priority (provider source) custom headers.
        override: Higher-priority (provider/model) custom headers.

    Returns:
        Merged headers, preserving the original value if either input is not a
        mapping so legacy malformed configurations keep their old behavior.
    """
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override if override is not None else base)
    merged = copy.deepcopy(base)
    index = {str(name).lower(): name for name in merged}
    for raw_name, value in override.items():
        name = str(raw_name)
        lower = name.lower()
        previous = index.get(lower)
        if previous is not None and previous != name:
            merged.pop(previous, None)
        merged[name] = copy.deepcopy(value)
        index[lower] = name
    return merged


def deep_merge_dicts(base: Any, override: Any) -> Any:
    """Recursively merge mappings, with override values winning on conflicts."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override if override is not None else base)
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge_dicts(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def merge_provider_custom_config(
    source_config: dict[str, Any], provider_config: dict[str, Any]
) -> dict[str, Any]:
    """Merge provider-source inherited custom fields into a provider config.

    Args:
        source_config: Provider source configuration.
        provider_config: Provider/model-specific configuration.

    Returns:
        A shallow merged configuration with custom header/body mappings merged
        at the field level instead of replacing the whole mapping.
    """
    merged = {**copy.deepcopy(source_config), **copy.deepcopy(provider_config)}
    if CUSTOM_HEADERS_FIELD in source_config or CUSTOM_HEADERS_FIELD in provider_config:
        merged[CUSTOM_HEADERS_FIELD] = merge_custom_headers(
            source_config.get(CUSTOM_HEADERS_FIELD),
            provider_config.get(CUSTOM_HEADERS_FIELD),
        )
    if (
        CUSTOM_EXTRA_BODY_FIELD in source_config
        or CUSTOM_EXTRA_BODY_FIELD in provider_config
    ):
        merged[CUSTOM_EXTRA_BODY_FIELD] = deep_merge_dicts(
            source_config.get(CUSTOM_EXTRA_BODY_FIELD),
            provider_config.get(CUSTOM_EXTRA_BODY_FIELD),
        )
    return merged
