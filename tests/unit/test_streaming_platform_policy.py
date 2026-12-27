"""Streaming is restricted to QQ Official bot private conversations."""

from types import SimpleNamespace

import pytest

from astrbot.core.pipeline.process_stage.method.agent_sub_stages.internal import (
    is_streaming_allowed,
)


def _event(platform: str, *, private: bool, extras: dict | None = None):
    return SimpleNamespace(
        get_platform_name=lambda: platform,
        is_private_chat=lambda: private,
        get_extra=lambda key, default=None: (extras or {}).get(key, default),
    )


@pytest.mark.parametrize(
    ("platform", "private", "expected"),
    [
        ("qq_official", True, True),
        ("qq_official_webhook", True, True),
        ("qq_official", False, False),
        ("qq_official_webhook", False, False),
        ("webchat", True, False),
        ("webchat", False, False),
        ("telegram", True, False),
        ("lark", True, False),
        ("aiocqhttp", True, False),
    ],
)
def test_streaming_requires_qq_official_private(platform, private, expected):
    assert is_streaming_allowed(_event(platform, private=private)) is expected
