"""newhuman runtime namespaces: group_sync / reply_guard config plumbing."""

from __future__ import annotations

from unittest.mock import MagicMock

from astrbot.builtin_stars.astrbot.group_chat_context import (
    DEFAULT_GROUP_SYNC_COLD_CNT,
    DEFAULT_GROUP_SYNC_COLD_INTERVAL_SEC,
    DEFAULT_GROUP_SYNC_HOT_CNT,
    DEFAULT_GROUP_SYNC_HOT_MIN_GAP_SEC,
    GroupChatContext,
    group_sync_enabled,
)
from astrbot.core.config.default import DEFAULT_CONFIG
from astrbot.core.pipeline.reply_guard import reply_guard_enabled

UMO = "aiocqhttp:GroupMessage:g1"


def _gcc(cfg):
    context = MagicMock()
    context.get_config.return_value = cfg
    return GroupChatContext(MagicMock(), context)


def test_default_config_exposes_newhuman_runtime_namespaces():
    nh = DEFAULT_CONFIG["newhuman"]
    # Safe default: the legacy rendered system prompt (v2 gate batch).
    assert nh["chat_context_mode"] == "prompt"
    assert nh["group_sync"] == {
        "enable": True,
        "scene_injection": True,
        "hot_enable": True,
        "hot_cnt": DEFAULT_GROUP_SYNC_HOT_CNT,
        "hot_min_gap_sec": DEFAULT_GROUP_SYNC_HOT_MIN_GAP_SEC,
        "cold_enable": True,
        "cold_cnt": DEFAULT_GROUP_SYNC_COLD_CNT,
        "cold_interval_sec": DEFAULT_GROUP_SYNC_COLD_INTERVAL_SEC,
    }
    assert nh["reply_guard"] == {"enable": True, "echo_action": "pass"}
    # Gate G2 defaults: no dedicated reviewer list, fail-closed policy.
    assert nh["postprocess"]["on_error"] == "refuse"
    assert nh["gate"] == {"llm": {"enabled": False, "provider_ids": []}}
    assert nh["simulation"] == {"enabled": False}


def test_sync_cfg_reads_newhuman_group_sync_namespace():
    gcc = _gcc(
        {
            "newhuman": {
                "group_sync": {
                    "enable": True,
                    "hot_enable": False,
                    "hot_cnt": 3,
                    "hot_min_gap_sec": 0,
                    "cold_enable": False,
                    "cold_cnt": 5,
                    "cold_interval_sec": 120,
                }
            }
        }
    )
    assert gcc.sync_cfg(UMO) == {
        "enabled": True,
        "scene": True,
        "hot_enabled": False,
        "hot_cnt": 3,
        "hot_min_gap_sec": 0,
        "cold_enabled": False,
        "cold_cnt": 5,
        "cold_interval_sec": 120,
    }


def test_sync_cfg_new_namespace_wins_over_legacy_bucket():
    gcc = _gcc(
        {
            "newhuman": {"group_sync": {"hot_cnt": 4}},
            "provider_ltm_settings": {
                "group_sync_enable": False,
                "group_sync_hot_cnt": 99,
                "group_sync_cold_cnt": 99,
            },
        }
    )
    cfg = gcc.sync_cfg(UMO)
    # New namespace present: legacy bucket is ignored entirely.
    assert cfg["hot_cnt"] == 4
    assert cfg["cold_cnt"] == DEFAULT_GROUP_SYNC_COLD_CNT
    assert cfg["enabled"] is True


def test_sync_cfg_falls_back_to_legacy_bucket():
    gcc = _gcc(
        {
            "provider_ltm_settings": {
                "group_sync_enable": False,
                "group_sync_hot_cnt": 7,
                "group_sync_cold_interval_sec": 300,
            }
        }
    )
    cfg = gcc.sync_cfg(UMO)
    assert cfg["enabled"] is False
    assert cfg["hot_cnt"] == 7
    assert cfg["cold_interval_sec"] == 300
    assert cfg["cold_cnt"] == DEFAULT_GROUP_SYNC_COLD_CNT


def test_sync_cfg_clamps_invalid_values():
    gcc = _gcc(
        {
            "newhuman": {
                "group_sync": {
                    "hot_cnt": 999,
                    "hot_min_gap_sec": "abc",
                    "cold_interval_sec": 10,
                    "enable": "off",
                }
            }
        }
    )
    cfg = gcc.sync_cfg(UMO)
    assert cfg["hot_cnt"] == DEFAULT_GROUP_SYNC_HOT_CNT
    assert cfg["hot_min_gap_sec"] == DEFAULT_GROUP_SYNC_HOT_MIN_GAP_SEC
    assert cfg["cold_interval_sec"] == DEFAULT_GROUP_SYNC_COLD_INTERVAL_SEC
    assert cfg["enabled"] is False


def test_sync_cfg_survives_malformed_config_shapes():
    for bad in (None, "nope", [], {"newhuman": "x"}, {"newhuman": {"group_sync": 5}}):
        cfg = _gcc(bad).sync_cfg(UMO)
        assert cfg["enabled"] is True
        assert cfg["hot_cnt"] == DEFAULT_GROUP_SYNC_HOT_CNT


def test_reply_guard_enabled_reads_switch():
    assert reply_guard_enabled(None) is True
    assert reply_guard_enabled({}) is True
    assert reply_guard_enabled({"newhuman": {"reply_guard": {"enable": True}}}) is True
    assert (
        reply_guard_enabled({"newhuman": {"reply_guard": {"enable": False}}}) is False
    )
    assert (
        reply_guard_enabled({"newhuman": {"reply_guard": {"enable": "off"}}}) is False
    )
    assert reply_guard_enabled({"newhuman": {"reply_guard": {"enable": "0"}}}) is False
    assert reply_guard_enabled({"newhuman": {"reply_guard": "junk"}}) is True


def test_group_sync_enabled_prefers_new_namespace():
    assert group_sync_enabled({}) is True
    assert group_sync_enabled({"newhuman": {"group_sync": {"enable": False}}}) is False
    assert (
        group_sync_enabled({"provider_ltm_settings": {"group_sync_enable": False}})
        is False
    )
    assert (
        group_sync_enabled(
            {
                "newhuman": {"group_sync": {"enable": True}},
                "provider_ltm_settings": {"group_sync_enable": False},
            }
        )
        is True
    )
    assert group_sync_enabled({"newhuman": {"group_sync": {"enable": "off"}}}) is False
