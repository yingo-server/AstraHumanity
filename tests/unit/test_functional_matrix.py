"""Cross-domain functional matrix tests ("排列组合" coverage).

Every test here composes at least two independent product axes (platform,
conversation type, streaming, segmentation, response-guard/postprocess,
provider protocol, message type) and asserts the *contract* rather than an
implementation detail.  The goal is to catch broken combinations that
single-axis unit tests miss.

Contract summary (current product decisions):
* Token streaming is allowed **only** for QQ Official (WebSocket or webhook)
  in private conversations, and only when no active response guard buffers the
  reply.
* WebChat panel replies are never segmented and never streamed.
* Segmented reply excludes webchat / qq_official_webhook; other platforms keep
  their configured segmenting.
* Response guards (persona post-processor) run on every final response
  regardless of platform or conversation type; refused replies are repaired
  when a persona objective exists, otherwise refused.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.pipeline.process_stage.method.agent_sub_stages.internal import (
    is_streaming_allowed,
)
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import MessageEventResult
from astrbot.core.newhuman.postprocess_hook import is_postprocess_enabled

PLATFORMS = [
    "qq_official",
    "qq_official_webhook",
    "webchat",
    "telegram",
    "lark",
    "aiocqhttp",
    "discord",
    "wecom_ai_bot",
    "slack",
]
CONVERSATION_TYPES = [True, False]


def _event(platform: str, *, private: bool, result: MessageEventResult | None = None):
    result = result or MessageEventResult(chain=[Plain("第一句。第二句？第三句！")])
    return SimpleNamespace(
        get_platform_name=lambda: platform,
        is_private_chat=lambda: private,
        get_result=lambda: result,
        get_extra=lambda key, default=None: default,
        set_extra=lambda key, value=None: None,
    )


# ---------------------------------------------------------------------------
# Axis 1 x 2: platform x conversation type -> token streaming gate
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("private", CONVERSATION_TYPES)
def test_matrix_streaming_gate(platform, private):
    event = _event(platform, private=private)
    expected = platform in {"qq_official", "qq_official_webhook"} and private
    assert is_streaming_allowed(event) is expected


@pytest.mark.parametrize("platform", PLATFORMS)
def test_matrix_streaming_blocked_when_platform_cannot_identify_private(platform):
    event = SimpleNamespace(
        get_platform_name=lambda: platform,
        is_private_chat=lambda: None,
    )
    assert bool(is_streaming_allowed(event)) is False


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("private", CONVERSATION_TYPES)
def test_matrix_streaming_blocked_when_required_lookup_raises(platform, private):
    def boom():
        raise RuntimeError("platform metadata unavailable")

    event = SimpleNamespace(
        get_platform_name=lambda: platform,
        is_private_chat=boom,
    )
    assert is_streaming_allowed(event) is False


# ---------------------------------------------------------------------------
# Axis 1 x 2: platform x conversation type -> segmented reply gate
# ---------------------------------------------------------------------------
def _respond_stage() -> RespondStage:
    stage = RespondStage()
    stage.enable_seg = True
    stage.only_llm_result = False
    return stage


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("private", CONVERSATION_TYPES)
def test_matrix_respond_segmentation_gate(platform, private):
    event = _event(platform, private=private)
    required = _respond_stage().is_seg_reply_required(event)
    if platform in {"webchat", "qq_official_webhook"}:
        assert required is False
    else:
        assert required is True


# ---------------------------------------------------------------------------
# Axis 3: response guard application (postprocess) across platforms/types
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("private", CONVERSATION_TYPES)
def test_matrix_postprocess_enabled_check_independent_of_platform(platform, private):
    """Postprocess enablement must not depend on the platform/chat type."""
    cfg = {"newhuman": {"postprocess": {"enable": True}}}
    star = SimpleNamespace(
        get_config=lambda umo=None: cfg,
        persona_manager=SimpleNamespace(service=object()),
    )
    event = SimpleNamespace(
        unified_msg_origin=f"{platform}:{'friend' if private else 'group'}:1",
        get_platform_name=lambda: platform,
        is_private_chat=lambda: private,
    )
    assert is_postprocess_enabled(star, event) is True
    cfg_disabled = {"newhuman": {"postprocess": {"enable": False}}}
    star_disabled = SimpleNamespace(get_config=lambda umo=None: cfg_disabled)
    assert is_postprocess_enabled(star_disabled, event) is False


# ---------------------------------------------------------------------------
# Axis 4: provider protocol x message content -> image part handling contract
# ---------------------------------------------------------------------------
def test_openai_custom_extra_body_merges_source_and_model():
    from astrbot.core.provider.custom_config import merge_provider_custom_config

    merged = merge_provider_custom_config(
        {
            "id": "s",
            "custom_headers": {"X-Title": "S"},
            "custom_extra_body": {"a": {"b": 1}},
        },
        {
            "id": "p",
            "custom_headers": {"x-title": "P"},
            "custom_extra_body": {"a": {"c": 2}},
        },
    )
    assert merged["custom_headers"] == {"x-title": "P"}
    assert merged["custom_extra_body"] == {"a": {"b": 1, "c": 2}}


def test_image_cache_rejects_path_traversal_call_id(tmp_path):
    import base64

    from astrbot.core.agent.tool_image_cache import ToolImageCache

    cache = ToolImageCache()
    cache._cache_dir = str(tmp_path / "cache")
    cache._initialized = True
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 16).decode()
    ref = cache.save_image(png, "image/png", "../../../escape_id", index=0)
    path = getattr(ref, "path", None) or getattr(ref, "file_path", None) or str(ref)
    assert str(tmp_path / "cache") in path
    assert ".." not in path.split(str(tmp_path / "cache"))[-1]
