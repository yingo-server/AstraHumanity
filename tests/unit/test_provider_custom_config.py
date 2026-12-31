"""Server-side guarantees for provider custom headers and request body."""

import pytest

from astrbot.core.provider.custom_config import (
    ProviderCustomConfigError,
    apply_provider_custom_config,
    merge_custom_headers,
    merge_provider_custom_config,
    normalize_custom_extra_body,
    normalize_custom_headers,
)
from astrbot.core.provider.manager import ProviderManager
from astrbot.dashboard.services.config_service import (
    PROVIDER_REDACTED_SECRET,
    redact_provider_secrets,
    restore_provider_secrets,
)


def test_normalize_custom_headers_coerces_scalars_and_dedupes_case():
    headers = normalize_custom_headers(
        {
            "X-Model": 1,
            "authorization": "Bearer first",
            "Authorization": "Bearer second",
        }
    )
    assert headers == {"X-Model": "1", "Authorization": "Bearer second"}


@pytest.mark.parametrize(
    "headers",
    [["bad"], {"Bad:Name": "v"}, {"X": {"nested": 1}}, {"X": "a\nb"}],
)
def test_normalize_custom_headers_rejects_unsafe_values(headers):
    with pytest.raises(ProviderCustomConfigError):
        normalize_custom_headers(headers)


def test_normalize_custom_extra_body_rejects_non_json_values():
    assert normalize_custom_extra_body({"reasoning_effort": "high"}) == {
        "reasoning_effort": "high"
    }
    with pytest.raises(ProviderCustomConfigError):
        normalize_custom_extra_body({"bad": object()})
    with pytest.raises(ProviderCustomConfigError):
        normalize_custom_extra_body(["not", "an", "object"])


def test_apply_provider_custom_config_leaves_absent_fields_absent():
    config = {"id": "p"}
    assert apply_provider_custom_config(config) == {"id": "p"}


def test_merge_headers_is_case_insensitive_and_body_merges_nested():
    merged = merge_provider_custom_config(
        {
            "id": "source",
            "custom_headers": {"X-Title": "Shared", "X-Source": "yes"},
            "custom_extra_body": {"google": {"safety": "low"}, "top": 1},
        },
        {
            "id": "model",
            "custom_headers": {"x-title": "Model"},
            "custom_extra_body": {"google": {"thinking": "high"}},
        },
    )
    assert merged["custom_headers"] == {"X-Source": "yes", "x-title": "Model"}
    assert merged["custom_extra_body"] == {
        "google": {"safety": "low", "thinking": "high"},
        "top": 1,
    }


def test_manager_merges_provider_source_custom_fields():
    manager = ProviderManager.__new__(ProviderManager)
    manager.provider_sources_config = [
        {
            "id": "source",
            "custom_headers": {"X-Title": "Shared", "X-Source": "yes"},
            "custom_extra_body": {"reasoning_effort": "low", "top_p": 0.9},
        }
    ]
    merged = manager.get_merged_provider_config(
        {
            "id": "model",
            "provider_source_id": "source",
            "custom_headers": {"X-Model": "yes"},
            "custom_extra_body": {"reasoning_effort": "high"},
        }
    )
    assert merged["id"] == "model"
    assert merged["custom_headers"] == {
        "X-Title": "Shared",
        "X-Source": "yes",
        "X-Model": "yes",
    }
    assert merged["custom_extra_body"] == {
        "reasoning_effort": "high",
        "top_p": 0.9,
    }


def test_redact_and_restore_sensitive_custom_headers():
    stored = {"Authorization": "Bearer secret-token", "X-Title": "keep"}
    redacted = redact_provider_secrets({"custom_headers": stored})
    assert redacted["custom_headers"]["Authorization"] == PROVIDER_REDACTED_SECRET
    assert redacted["custom_headers"]["X-Title"] == "keep"
    restored = restore_provider_secrets(redacted, {"custom_headers": stored})
    assert restored["custom_headers"] == stored
