"""Migration of legacy provider_ltm_settings group_sync keys into newhuman."""

from __future__ import annotations

import copy

from astrbot.core.config.default import DEFAULT_CONFIG
from astrbot.core.utils.migra_helper import _migrate_group_sync_config

DEFAULTS = DEFAULT_CONFIG["newhuman"]["group_sync"]
LEGACY_MAP = {
    "enable": "group_sync_enable",
    "hot_enable": "group_sync_hot_enable",
    "hot_cnt": "group_sync_hot_cnt",
    "hot_min_gap_sec": "group_sync_hot_min_gap_sec",
    "cold_enable": "group_sync_cold_enable",
    "cold_cnt": "group_sync_cold_cnt",
    "cold_interval_sec": "group_sync_cold_interval_sec",
}
LEGACY_VALUES = {
    "group_sync_enable": False,
    "group_sync_hot_enable": False,
    "group_sync_hot_cnt": 4,
    "group_sync_hot_min_gap_sec": 30,
    "group_sync_cold_enable": False,
    "group_sync_cold_cnt": 7,
    "group_sync_cold_interval_sec": 95,
}


def test_legacy_values_move_into_new_namespace():
    config = {"provider_ltm_settings": copy.deepcopy(LEGACY_VALUES)}

    assert _migrate_group_sync_config(config) is True

    sync = config["newhuman"]["group_sync"]
    for key, old_key in LEGACY_MAP.items():
        assert sync[key] == LEGACY_VALUES[old_key]
        assert type(sync[key]) is type(LEGACY_VALUES[old_key])
    assert sync == {
        **DEFAULTS,
        "enable": False,
        "hot_enable": False,
        "hot_cnt": 4,
        "hot_min_gap_sec": 30,
        "cold_enable": False,
        "cold_cnt": 7,
        "cold_interval_sec": 95,
    }
    # Legacy keys are retained for downgrades and manual inspection.
    assert config["provider_ltm_settings"] == LEGACY_VALUES


def test_existing_new_namespace_values_are_not_overwritten():
    config = {
        "newhuman": {"group_sync": {"enable": True, "hot_cnt": 99}},
        "provider_ltm_settings": {
            "group_sync_enable": False,
            "group_sync_hot_cnt": 3,
            "group_sync_cold_cnt": 12,
        },
    }

    assert _migrate_group_sync_config(config) is True

    sync = config["newhuman"]["group_sync"]
    assert sync["enable"] is True
    assert sync["hot_cnt"] == 99
    # Missing keys are still filled from the legacy bucket.
    assert sync["cold_cnt"] == 12
    # Keys without a legacy value fall back to the documented defaults.
    assert sync["hot_min_gap_sec"] == DEFAULTS["hot_min_gap_sec"]
    assert sync["cold_interval_sec"] == DEFAULTS["cold_interval_sec"]


def test_invalid_legacy_values_are_skipped():
    config = {
        "provider_ltm_settings": {
            "group_sync_enable": "abc",
            "group_sync_hot_enable": None,
            "group_sync_hot_cnt": "abc",
            "group_sync_hot_min_gap_sec": None,
            "group_sync_cold_enable": 1,
            "group_sync_cold_cnt": True,
            "group_sync_cold_interval_sec": [600],
        }
    }

    assert _migrate_group_sync_config(config) is True

    sync = config["newhuman"]["group_sync"]
    for key, value in DEFAULTS.items():
        assert sync[key] == value
        assert type(sync[key]) is type(value)
    assert sync["enable"] is True
    assert sync["cold_enable"] is True


def test_invalid_legacy_values_do_not_block_valid_ones():
    config = {
        "provider_ltm_settings": {
            "group_sync_enable": "abc",
            "group_sync_cold_cnt": 9,
        }
    }

    assert _migrate_group_sync_config(config) is True

    sync = config["newhuman"]["group_sync"]
    assert sync["enable"] == DEFAULTS["enable"]
    assert sync["cold_cnt"] == 9


def test_migration_is_idempotent():
    config = {"provider_ltm_settings": copy.deepcopy(LEGACY_VALUES)}

    assert _migrate_group_sync_config(config) is True
    snapshot = copy.deepcopy(config)

    assert _migrate_group_sync_config(config) is False
    assert config == snapshot
    for key in config:
        assert config[key] == snapshot[key]


def test_migrated_config_without_legacy_keys_is_untouched():
    config = {
        "newhuman": {"group_sync": copy.deepcopy(DEFAULTS)},
        "provider_ltm_settings": {"group_sync_enable": False},
    }

    assert _migrate_group_sync_config(config) is False
    assert config == {
        "newhuman": {"group_sync": DEFAULTS},
        "provider_ltm_settings": {"group_sync_enable": False},
    }


def test_config_without_legacy_keys_is_untouched():
    configs = [
        {},
        {"provider_ltm_settings": {}},
        {"provider_ltm_settings": {"group_icl_enable": True}},
        {"provider_ltm_settings": "junk"},
        {"newhuman": {"group_sync": {"enable": False}}},
    ]

    for config in configs:
        snapshot = copy.deepcopy(config)
        assert _migrate_group_sync_config(config) is False
        assert config == snapshot


def test_missing_new_namespace_is_created_from_defaults_plus_legacy():
    config = {
        "provider_ltm_settings": {"group_sync_hot_cnt": 6},
    }

    assert _migrate_group_sync_config(config) is True

    assert config["newhuman"]["group_sync"] == {
        **DEFAULTS,
        "hot_cnt": 6,
    }


def test_non_object_group_sync_is_replaced():
    for junk in (5, "junk", None, []):
        config = {
            "newhuman": {"group_sync": junk},
            "provider_ltm_settings": {"group_sync_cold_cnt": 8},
        }

        assert _migrate_group_sync_config(config) is True
        assert config["newhuman"]["group_sync"] == {**DEFAULTS, "cold_cnt": 8}
        assert _migrate_group_sync_config(config) is False


def test_new_namespace_extra_keys_are_preserved():
    config = {
        "newhuman": {"group_sync": {"custom_flag": True}},
        "provider_ltm_settings": {"group_sync_cold_cnt": 8},
    }

    assert _migrate_group_sync_config(config) is True
    assert config["newhuman"]["group_sync"] == {
        "custom_flag": True,
        **DEFAULTS,
        "cold_cnt": 8,
    }


def test_non_object_newhuman_is_not_clobbered():
    config = {
        "newhuman": "junk",
        "provider_ltm_settings": copy.deepcopy(LEGACY_VALUES),
    }

    assert _migrate_group_sync_config(config) is False
    assert config == {
        "newhuman": "junk",
        "provider_ltm_settings": LEGACY_VALUES,
    }
