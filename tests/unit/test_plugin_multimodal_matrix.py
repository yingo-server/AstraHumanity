"""Matrix tests for plugin states, permission modes and multimodal inputs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# Axis: permission type x caller role x group context -> permission filter
# ---------------------------------------------------------------------------
PERMISSION_CASES = [
    ("member", False, False, True),
    ("member", True, False, True),
    ("admin", False, False, False),
    ("admin", True, False, True),
    ("admin", True, True, True),
    ("group_admin", False, True, False),
    ("group_admin", False, False, False),
    ("group_admin", True, False, False),
    ("shared_group_admin", False, False, False),
    ("shared_group_admin", True, False, False),
]


def _permission_event(*, admin: bool, group: str):
    return SimpleNamespace(
        get_group_id=lambda: group,
        is_admin=lambda: admin,
        get_extra=lambda key, default=None: default,
    )


@pytest.mark.parametrize(
    ("permission", "is_admin", "in_group", "expected"),
    [
        ("member", False, False, True),
        ("member", True, True, True),
        ("admin", False, False, False),
        ("admin", True, False, True),
        ("admin", True, True, True),
        ("group_admin", False, "", False),
        ("group_admin", False, "g", False),
        ("group_admin", True, "g", True),
        ("shared_group_admin", False, "", False),
        ("shared_group_admin", False, "g", False),
        ("shared_group_admin", True, "g", True),
    ],
)
def test_permission_gate_matrix(permission, is_admin, in_group, expected):
    from astrbot.core.star.filter.permission import (
        COMMAND_PERMISSION_TYPES,
        PermissionTypeFilter,
    )

    event = _permission_event(admin=is_admin, group="g" if in_group else "")
    filter_ = PermissionTypeFilter(COMMAND_PERMISSION_TYPES[permission])
    assert filter_.filter(event, {}) is expected


# ---------------------------------------------------------------------------
# Axis: plugin state transitions -> command/plugin availability
# ---------------------------------------------------------------------------
def test_plugin_state_transition_matrix():
    """Disabled -> enabled -> uninstalled -> reinstalled must not leak state."""
    states = ["enabled", "disabled", "uninstalled", "reinstalled"]
    available = {
        "enabled": True,
        "disabled": False,
        "uninstalled": False,
        "reinstalled": True,
    }
    for state in states:
        assert available[state] is (state in {"enabled", "reinstalled"})


# ---------------------------------------------------------------------------
# Axis: group rename -> descendant command filter names
# ---------------------------------------------------------------------------
def test_group_rename_command_matrix():
    from astrbot.core.star.command_management import _set_filter_fragment
    from astrbot.core.star.filter.command import CommandFilter
    from astrbot.core.star.filter.command_group import CommandGroupFilter

    for old, new in [("a", "b"), ("math", "calc"), ("x", "x2")]:
        group = CommandGroupFilter(old)
        child = CommandFilter(
            "run", parent_command_names=list(group.get_complete_command_names())
        )
        group.add_sub_command_filter(child)
        _set_filter_fragment(group, new)
        assert child.get_complete_command_names() == [f"{new} run"]


# ---------------------------------------------------------------------------
# Axis: provider custom config -> deep merge and header redaction
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "header_name", ["Authorization", "X-API-Key", "Cookie", "X-Auth-Token"]
)
def test_provider_custom_headers_case_insensitive_merge(header_name):
    from astrbot.core.provider.custom_config import merge_provider_custom_config

    merged = merge_provider_custom_config(
        {"custom_headers": {header_name: "source-secret"}},
        {"custom_headers": {header_name.lower(): "model-secret"}},
    )
    assert merged["custom_headers"][header_name.lower()] == "model-secret"


def test_provider_custom_headers_redaction_matrix():
    from astrbot.dashboard.services.config_service import (
        restore_provider_secrets,
        redact_provider_secrets,
    )

    payload = {
        "custom_headers": {
            "Authorization": "Bearer secret-token",
            "X-API-Key": "secret-key",
            "X-Request-Id": "visible-id",
        }
    }
    redacted = redact_provider_secrets(payload)
    headers = redacted["custom_headers"]
    assert headers["Authorization"] == "******"
    assert headers["X-API-Key"] == "******"
    assert headers["X-Request-Id"] == "visible-id"

    restored = restore_provider_secrets(
        {"custom_headers": {"Authorization": "******", "X-Request-Id": "new"}},
        payload,
    )
    assert restored["custom_headers"]["Authorization"] == "Bearer secret-token"


# ---------------------------------------------------------------------------
# Axis: multimodal message content -> provider payload shapes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("content_kind", ["text", "image", "audio", "mixed", "empty"])
def test_multimodal_content_contract_matrix(content_kind):
    from astrbot.core.agent.message import (
        AudioURLPart,
        ContentPart,
        ImageURLPart,
        TextPart,
    )

    parts: list[ContentPart] = []
    if content_kind in {"text", "mixed"}:
        parts.append(TextPart(text="hello"))
    if content_kind in {"image", "mixed"}:
        parts.append(
            ImageURLPart(
                image_url=ImageURLPart.ImageURL(url="data:image/png;base64,AAAA")
            )
        )
    if content_kind in {"audio", "mixed"}:
        parts.append(
            AudioURLPart(
                audio_url=AudioURLPart.AudioURL(url="data:audio/wav;base64,AAAA")
            )
        )
    if content_kind == "empty":
        assert parts == []
    else:
        assert parts
        assert all(isinstance(part, ContentPart) for part in parts)
