"""Consistency guards for the ``newhuman`` config namespace (defects #26/#27).

Three views of the same namespace must agree:

* the metadata the WebUI renders (``CONFIG_METADATA_3``),
* the shipped defaults (``DEFAULT_CONFIG["newhuman"]``),
* what the code actually reads (``manager`` / ``group_chat_context`` /
  ``reply_guard`` / ``core_lifecycle``).

A key that exists only in the metadata is a *ghost switch*: the dashboard
shows a toggle that nothing reads.  A key that exists only in
``DEFAULT_CONFIG`` is *undeclared*: it can never be edited from the WebUI.
Both directions are checked here, and the consistent key set is printed so a
failing run shows the full picture.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from astrbot.builtin_stars.astrbot.group_chat_context import (
    DEFAULT_GROUP_SYNC_COLD_CNT,
    DEFAULT_GROUP_SYNC_COLD_INTERVAL_SEC,
    DEFAULT_GROUP_SYNC_HOT_CNT,
    DEFAULT_GROUP_SYNC_HOT_MIN_GAP_SEC,
    GroupChatContext,
)
from astrbot.core.config.default import CONFIG_METADATA_3, DEFAULT_CONFIG
from astrbot.core.newhuman.postprocess_hook import _on_error_policy
from astrbot.core.newhuman.render import CHAT_CONTEXT_MODES
from astrbot.core.newhuman.settings import DEFAULT_NEWHUMAN_SETTINGS, newhuman_settings
from astrbot.core.pipeline.reply_guard import (
    ECHO_ACTION_DROP,
    ECHO_ACTION_PASS,
    reply_guard_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NEWHUMAN_PREFIX = "newhuman."
LOCALES = ("zh-CN", "en-US", "ja-JP", "ru-RU")
I18N_PATH = "dashboard/src/i18n/locales/{locale}/features/config-metadata.json"

#: ``type`` values the WebUI understands for a config field.
METADATA_TYPES = {"bool", "int", "float", "string", "text", "list"}

#: Keys the WebUI shows for ``newhuman.group_sync`` and whether they are bools.
GROUP_SYNC_BOOL_KEYS = ("enable", "scene_injection", "hot_enable", "cold_enable")
GROUP_SYNC_INT_KEYS = ("hot_cnt", "hot_min_gap_sec", "cold_cnt", "cold_interval_sec")

#: Bounds enforced by ``group_chat_context.sync_cfg``: default must sit inside.
GROUP_SYNC_INT_BOUNDS = {
    "hot_cnt": (1, 200),
    "hot_min_gap_sec": (0, 3600),
    "cold_cnt": (1, 200),
    "cold_interval_sec": (30, None),
}


def _leaf_paths(mapping: dict, prefix: str = "") -> dict:
    """Flatten a nested config dict into ``{"a.b.c": value}`` leaf paths."""
    out: dict = {}
    for key, value in mapping.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            out.update(_leaf_paths(value, path))
        else:
            out[path] = value
    return out


def _collect_metadata() -> dict:
    """Every ``newhuman.*`` field declared in ``CONFIG_METADATA_3``.

    Returns ``{field_key: {"entry": ..., "group": ..., "section": ...}}`` so
    the i18n lookup path (``group.section.<field_key>``) can be derived.
    """
    found: dict = {}

    def walk(items: dict, group: str, section: str) -> None:
        for key, value in items.items():
            if not isinstance(value, dict):
                continue
            if isinstance(key, str) and key.startswith(NEWHUMAN_PREFIX):
                found[key] = {"entry": value, "group": group, "section": section}
                continue
            nested = value.get("items")
            if isinstance(nested, dict):
                walk(nested, group, key)

    for group_key, group_data in CONFIG_METADATA_3.items():
        for section_key, section_data in (group_data.get("metadata") or {}).items():
            items = section_data.get("items")
            if isinstance(items, dict):
                walk(items, group_key, section_key)
    return found


NEWHUMAN_METADATA = _collect_metadata()
NEWHUMAN_DEFAULTS = _leaf_paths(DEFAULT_CONFIG["newhuman"], "newhuman")


def build_consistency_report() -> dict:
    """Compare metadata-declared keys with the shipped default leaf paths."""
    declared = set(NEWHUMAN_METADATA)
    shipped = set(NEWHUMAN_DEFAULTS)
    return {
        "consistent": sorted(declared & shipped),
        "ghost_metadata_only": sorted(declared - shipped),
        "missing_metadata": sorted(shipped - declared),
    }


def format_consistency_report(report: dict | None = None) -> str:
    """Human-readable dump of the comparison; printed by the tests."""
    report = report if report is not None else build_consistency_report()
    lines = [
        "newhuman config key report: "
        f"{len(report['consistent'])} consistent, "
        f"{len(report['ghost_metadata_only'])} ghost (metadata only), "
        f"{len(report['missing_metadata'])} undeclared (DEFAULT_CONFIG only)",
    ]
    for key in report["consistent"]:
        lines.append(f"  ok         {key}")
    for key in report["ghost_metadata_only"]:
        lines.append(
            f"  GHOST      {key} (in CONFIG_METADATA_3, not in DEFAULT_CONFIG)"
        )
    for key in report["missing_metadata"]:
        lines.append(
            f"  UNDECLARED {key} (in DEFAULT_CONFIG, not in CONFIG_METADATA_3)"
        )
    return "\n".join(lines)


class _RecordingDict(dict):
    """A dict that records every key read through ``get``/``[]``."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads: list[str] = []

    def get(self, key, default=None):
        self.reads.append(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.reads.append(key)
        return super().__getitem__(key)


def _load_i18n(locale: str) -> dict:
    return json.loads((REPO_ROOT / I18N_PATH.format(locale=locale)).read_text("utf-8"))


def _i18n_node(doc: dict, group: str, section: str, field_key: str):
    """Resolve ``group.section.<field_key>`` (dotted) inside a locale document."""
    node = ((doc.get(group) or {}).get(section)) or {}
    for part in field_key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _newhuman_i18n_leaves(doc: dict) -> dict:
    """All ``newhuman.*`` leaf paths per (group, section) in a locale document."""
    out: dict = {}

    def walk(node: dict, group: str, section: str, prefix: str) -> None:
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                if "description" in value or "hint" in value:
                    out[(group, section, NEWHUMAN_PREFIX + path)] = value
                else:
                    walk(value, group, section, path)

    for group_key, group_data in doc.items():
        if not isinstance(group_data, dict):
            continue
        for section_key, section_data in group_data.items():
            if not isinstance(section_data, dict):
                continue
            newhuman = section_data.get("newhuman")
            if isinstance(newhuman, dict):
                walk(newhuman, group_key, section_key, "")
    return out


# --------------------------------------------------------------------------- #
# 1. Metadata <-> DEFAULT_CONFIG key sets (ghost / undeclared switches)
# --------------------------------------------------------------------------- #


def test_metadata_and_default_config_declare_the_same_newhuman_keys(capsys):
    report = build_consistency_report()
    print(format_consistency_report(report))
    captured = capsys.readouterr().out

    assert not report["ghost_metadata_only"], (
        "ghost switch(es): declared in CONFIG_METADATA_3 but missing from "
        f"DEFAULT_CONFIG['newhuman']: {report['ghost_metadata_only']}\n{captured}"
    )
    assert not report["missing_metadata"], (
        "undeclared switch(es): present in DEFAULT_CONFIG['newhuman'] but "
        f"missing from CONFIG_METADATA_3: {report['missing_metadata']}\n{captured}"
    )


def test_consistency_report_covers_every_newhuman_key(capsys):
    report = build_consistency_report()
    print(format_consistency_report(report))
    captured = capsys.readouterr().out

    declared = set(NEWHUMAN_METADATA)
    shipped = set(NEWHUMAN_DEFAULTS)
    assert declared == shipped == set(report["consistent"])
    assert report["consistent"], "no newhuman keys were discovered at all"

    # Both sides must be discovered by the helpers, not silently empty.
    assert "newhuman.chat_context_mode" in declared
    assert "newhuman.reply_guard.echo_action" in declared
    assert "newhuman.group_sync.scene_injection" in declared
    assert "newhuman.postprocess.on_error" in declared
    assert "newhuman.facts_retention_days" in shipped
    # Gate G2 and the simulation kill switch are declared on both sides.
    assert "newhuman.gate.llm.enabled" in declared
    assert "newhuman.gate.llm.provider_ids" in declared
    assert "newhuman.simulation.enabled" in declared

    # Every consistent key shows up in the printable report, and every key
    # resolves to a concrete (group, section) so its i18n path is well defined.
    for key in report["consistent"]:
        assert f"ok         {key}" in captured
        meta = NEWHUMAN_METADATA[key]
        assert meta["group"] and meta["section"]


# --------------------------------------------------------------------------- #
# 2. Metadata field shape / types
# --------------------------------------------------------------------------- #


def test_newhuman_metadata_entries_are_well_formed():
    problems = []
    for key, meta in sorted(NEWHUMAN_METADATA.items()):
        entry = meta["entry"]
        description = entry.get("description")
        hint = entry.get("hint")
        if not isinstance(description, str) or not description.strip():
            problems.append(f"{key}: empty description")
        if not isinstance(hint, str) or not hint.strip():
            problems.append(f"{key}: empty hint")
        if entry.get("type") not in METADATA_TYPES:
            problems.append(f"{key}: unsupported type {entry.get('type')!r}")
        options = entry.get("options")
        if options is not None:
            if not isinstance(options, list) or not options:
                problems.append(f"{key}: options must be a non-empty list")
            elif not all(isinstance(option, str) for option in options):
                problems.append(f"{key}: options must be strings, got {options!r}")
    assert not problems, "malformed newhuman metadata:\n" + "\n".join(problems)


def test_newhuman_metadata_types_match_default_values():
    expected_python_types = {
        "bool": bool,
        "int": int,
        "float": float,
        "string": str,
        "text": str,
        "list": list,
    }
    problems = []
    for key, meta in sorted(NEWHUMAN_METADATA.items()):
        declared_type = meta["entry"]["type"]
        value = NEWHUMAN_DEFAULTS[key]
        python_type = expected_python_types[declared_type]
        if declared_type == "int" and isinstance(value, bool):
            problems.append(f"{key}: metadata says int, default is bool {value!r}")
        elif declared_type == "float" and isinstance(value, bool):
            problems.append(f"{key}: metadata says float, default is bool {value!r}")
        elif not isinstance(value, python_type):
            problems.append(
                f"{key}: metadata says {declared_type}, default is "
                f"{type(value).__name__} ({value!r})"
            )
    assert not problems, "metadata/default type mismatches:\n" + "\n".join(problems)


def test_newhuman_metadata_defaults_are_within_declared_options():
    problems = []
    for key, meta in sorted(NEWHUMAN_METADATA.items()):
        options = meta["entry"].get("options")
        if options is None:
            continue
        value = NEWHUMAN_DEFAULTS[key]
        if value not in options:
            problems.append(
                f"{key}: DEFAULT_CONFIG value {value!r} not in metadata "
                f"options {options!r}"
            )
    assert not problems, "defaults outside their enum:\n" + "\n".join(problems)


def test_newhuman_metadata_conditions_reference_declared_keys():
    problems = []
    for key, meta in sorted(NEWHUMAN_METADATA.items()):
        for cond_key, cond_value in (meta["entry"].get("condition") or {}).items():
            if not cond_key.startswith(NEWHUMAN_PREFIX):
                continue
            if cond_key not in NEWHUMAN_DEFAULTS:
                problems.append(f"{key}: condition references unknown key {cond_key!r}")
                continue
            target = NEWHUMAN_DEFAULTS[cond_key]
            if isinstance(cond_value, bool) != isinstance(target, bool):
                problems.append(
                    f"{key}: condition on {cond_key!r} compares {cond_value!r} "
                    f"against a default of type {type(target).__name__}"
                )
    assert not problems, "dangling metadata conditions:\n" + "\n".join(problems)


# --------------------------------------------------------------------------- #
# 3. Enum / type consistency with the code-side legal sets
# --------------------------------------------------------------------------- #


def test_chat_context_mode_options_match_code_enum():
    entry = NEWHUMAN_METADATA["newhuman.chat_context_mode"]["entry"]
    options = entry["options"]
    default = DEFAULT_CONFIG["newhuman"]["chat_context_mode"]

    # Every mode the code knows about is offered, plus the dual_phase mode
    # introduced with the v2 gate work (render.py owns the code-side tuple and
    # is updated by its own change; tolerate either state here).
    assert set(CHAT_CONTEXT_MODES) <= set(options)
    assert set(options) - set(CHAT_CONTEXT_MODES) <= {"dual_phase"}
    assert "dual_phase" in options
    assert len(options) == len(set(options)) == 3
    assert default in options
    # Safe default: the legacy rendered system prompt.
    assert default == "prompt"
    # The default is the first option the WebUI renders.
    assert options[0] == default


def test_reply_guard_echo_action_options_match_code_enum():
    entry = NEWHUMAN_METADATA["newhuman.reply_guard.echo_action"]["entry"]
    options = entry["options"]
    default = DEFAULT_CONFIG["newhuman"]["reply_guard"]["echo_action"]

    assert set(options) == {ECHO_ACTION_PASS, ECHO_ACTION_DROP}
    assert len(options) == len(set(options))
    assert default == ECHO_ACTION_PASS
    assert default in options
    assert options[0] == default
    # The code-side guard accepts exactly the two declared options.
    for option in options:
        assert (
            reply_guard_settings(
                {"newhuman": {"reply_guard": {"echo_action": option}}}
            )["echo_action"]
            == option
        )


def test_postprocess_on_error_options_match_code_enum():
    """Gate G2 is fail-closed: ``refuse`` is the only honoured policy.

    ``pass`` stays declared so existing configs still render in the WebUI, but
    the code reads it as ``refuse`` (with a deprecation warning).
    """
    entry = NEWHUMAN_METADATA["newhuman.postprocess.on_error"]["entry"]
    options = entry["options"]
    default = DEFAULT_CONFIG["newhuman"]["postprocess"]["on_error"]

    assert set(options) == {"pass", "refuse"}
    assert len(options) == len(set(options))
    assert default == "refuse"
    assert default in options
    assert options[0] == default
    # Every value — including the legacy "pass" — resolves to "refuse".
    for option in options:
        assert _on_error_policy({"on_error": option}) == "refuse"
    assert _on_error_policy({"on_error": "explode"}) == "refuse"
    assert _on_error_policy({"on_error": ""}) == "refuse"
    assert _on_error_policy({}) == "refuse"
    # ``DEFAULT_NEWHUMAN_SETTINGS`` must agree with the shipped default.
    assert DEFAULT_NEWHUMAN_SETTINGS["postprocess"]["on_error"] == "refuse"


def test_gate_llm_and_simulation_defaults_match_metadata():
    """Gate G2 defaults: dedicated provider list off, nothing configured."""
    newhuman = DEFAULT_CONFIG["newhuman"]
    assert newhuman["gate"] == {"llm": {"enabled": False, "provider_ids": []}}
    assert newhuman["simulation"] == {"enabled": False}

    enabled = NEWHUMAN_METADATA["newhuman.gate.llm.enabled"]["entry"]
    assert enabled["type"] == "bool"
    assert newhuman["gate"]["llm"]["enabled"] is False

    provider_ids = NEWHUMAN_METADATA["newhuman.gate.llm.provider_ids"]["entry"]
    assert provider_ids["type"] == "list"
    assert provider_ids.get("items") == {"type": "string"}
    # The WebUI renders this list with the multi-provider selector.
    assert provider_ids.get("_special") == "select_providers"
    assert newhuman["gate"]["llm"]["provider_ids"] == []

    simulation = NEWHUMAN_METADATA["newhuman.simulation.enabled"]["entry"]
    assert simulation["type"] == "bool"
    assert newhuman["simulation"]["enabled"] is False

    # ``DEFAULT_NEWHUMAN_SETTINGS`` carries the same shapes so the runtime
    # reader always sees a merged gate section even when the key is missing.
    assert DEFAULT_NEWHUMAN_SETTINGS["gate"] == {
        "llm": {"enabled": False, "provider_ids": []}
    }
    assert DEFAULT_NEWHUMAN_SETTINGS["simulation"] == {"enabled": False}


def test_gate_settings_merge_keeps_unknown_sections():
    merged = newhuman_settings(
        {"newhuman": {"gate": {"llm": {"enabled": True, "provider_ids": ["p1"]}}}}
    )
    assert merged["gate"] == {"llm": {"enabled": True, "provider_ids": ["p1"]}}
    # Missing keys fall back to the defaults.
    assert newhuman_settings({})["gate"] == {
        "llm": {"enabled": False, "provider_ids": []}
    }
    assert (
        newhuman_settings({"newhuman": {"gate": {"llm": {"enabled": True}}}})["gate"][
            "llm"
        ]["provider_ids"]
        == []
    )
    # Non-dict overrides of the gate section are ignored, not crashed on.
    assert newhuman_settings({"newhuman": {"gate": "junk"}})["gate"] == {
        "llm": {"enabled": False, "provider_ids": []}
    }


def test_group_sync_types_and_bounds_match_code():
    sync = DEFAULT_CONFIG["newhuman"]["group_sync"]
    namespace = sorted(
        k for k in NEWHUMAN_DEFAULTS if k.startswith("newhuman.group_sync.")
    )
    assert namespace == sorted(
        [f"newhuman.group_sync.{k}" for k in GROUP_SYNC_BOOL_KEYS + GROUP_SYNC_INT_KEYS]
    )

    for name in GROUP_SYNC_BOOL_KEYS:
        value = sync[name]
        assert isinstance(value, bool), f"group_sync.{name} must be bool, got {value!r}"
        assert (
            NEWHUMAN_METADATA[f"newhuman.group_sync.{name}"]["entry"]["type"] == "bool"
        )

    for name in GROUP_SYNC_INT_KEYS:
        value = sync[name]
        assert isinstance(value, int) and not isinstance(value, bool)
        assert (
            NEWHUMAN_METADATA[f"newhuman.group_sync.{name}"]["entry"]["type"] == "int"
        )
        minimum, maximum = GROUP_SYNC_INT_BOUNDS[name]
        assert value >= minimum, f"group_sync.{name}={value} < {minimum}"
        if maximum is not None:
            assert value <= maximum, f"group_sync.{name}={value} > {maximum}"

    # The defaults must be the same numbers the reader falls back to.
    assert sync["hot_cnt"] == DEFAULT_GROUP_SYNC_HOT_CNT
    assert sync["hot_min_gap_sec"] == DEFAULT_GROUP_SYNC_HOT_MIN_GAP_SEC
    assert sync["cold_cnt"] == DEFAULT_GROUP_SYNC_COLD_CNT
    assert sync["cold_interval_sec"] == DEFAULT_GROUP_SYNC_COLD_INTERVAL_SEC


def test_reply_guard_types_and_defaults():
    guard = DEFAULT_CONFIG["newhuman"]["reply_guard"]
    assert sorted(guard) == ["echo_action", "enable"]
    assert guard["enable"] is True
    assert isinstance(guard["enable"], bool)
    assert NEWHUMAN_METADATA["newhuman.reply_guard.enable"]["entry"]["type"] == "bool"
    assert guard["echo_action"] == ECHO_ACTION_PASS
    assert isinstance(guard["echo_action"], str)
    assert (
        NEWHUMAN_METADATA["newhuman.reply_guard.echo_action"]["entry"]["type"]
        == "string"
    )


def test_facts_retention_days_default_is_a_non_negative_int():
    value = DEFAULT_CONFIG["newhuman"]["facts_retention_days"]
    assert isinstance(value, int) and not isinstance(value, bool)
    assert value >= 0
    assert value == 30
    assert NEWHUMAN_METADATA["newhuman.facts_retention_days"]["entry"]["type"] == "int"


# --------------------------------------------------------------------------- #
# 4. Code-side readers use exactly the declared keys
# --------------------------------------------------------------------------- #


def test_group_sync_reader_reads_exactly_the_declared_keys():
    sync = _RecordingDict(
        {
            "enable": False,
            "scene_injection": False,
            "hot_enable": False,
            "hot_cnt": 7,
            "hot_min_gap_sec": 11,
            "cold_enable": False,
            "cold_cnt": 13,
            "cold_interval_sec": 77,
        }
    )
    context = MagicMock()
    context.get_config.return_value = {"newhuman": {"group_sync": sync}}
    cfg = GroupChatContext(MagicMock(), context).sync_cfg("aiocqhttp:GroupMessage:g1")

    assert set(sync.reads) == {
        "enable",
        "scene_injection",
        "hot_enable",
        "hot_cnt",
        "hot_min_gap_sec",
        "cold_enable",
        "cold_cnt",
        "cold_interval_sec",
    }
    # Every key it read is declared in both metadata and defaults.
    for name in sync.reads:
        assert f"newhuman.group_sync.{name}" in NEWHUMAN_METADATA
        assert f"newhuman.group_sync.{name}" in NEWHUMAN_DEFAULTS
    assert cfg["enabled"] is False
    assert cfg["scene"] is False
    assert cfg["hot_cnt"] == 7
    assert cfg["cold_interval_sec"] == 77


def test_reply_guard_reader_reads_exactly_the_declared_keys():
    guard = _RecordingDict({"enable": False, "echo_action": ECHO_ACTION_DROP})
    settings = reply_guard_settings({"newhuman": {"reply_guard": guard}})

    assert set(guard.reads) == {"enable", "echo_action"}
    assert settings == {"enable": False, "echo_action": ECHO_ACTION_DROP}
    for name in guard.reads:
        assert f"newhuman.reply_guard.{name}" in NEWHUMAN_METADATA
        assert f"newhuman.reply_guard.{name}" in NEWHUMAN_DEFAULTS


def test_chat_context_mode_reader_round_trips_through_settings():
    assert (
        newhuman_settings({})["chat_context_mode"]
        == (DEFAULT_CONFIG["newhuman"]["chat_context_mode"])
    )
    for mode in CHAT_CONTEXT_MODES:
        merged = newhuman_settings({"newhuman": {"chat_context_mode": mode}})
        assert merged["chat_context_mode"] == mode

    manager_src = (REPO_ROOT / "astrbot/core/newhuman/manager.py").read_text("utf-8")
    assert (
        'newhuman_settings(self._config_for(umo)).get("chat_context_mode")'
        in manager_src
    )
    assert "CHAT_CONTEXT_MODES" in manager_src


def test_facts_retention_reader_uses_the_declared_key():
    lifecycle_src = (REPO_ROOT / "astrbot/core/core_lifecycle.py").read_text("utf-8")
    assert 'section.get("facts_retention_days"' in lifecycle_src
    assert "newhuman.facts_retention_days" in lifecycle_src
    assert "newhuman.facts_retention_days" in NEWHUMAN_DEFAULTS


def test_settings_module_defaults_do_not_drift_from_default_config():
    settings_leaves = _leaf_paths(DEFAULT_NEWHUMAN_SETTINGS)
    problems = []
    for path, value in sorted(settings_leaves.items()):
        full = f"{NEWHUMAN_PREFIX}{path}"
        if full not in NEWHUMAN_DEFAULTS:
            problems.append(f"newhuman.{path}: in DEFAULT_NEWHUMAN_SETTINGS only")
            continue
        shipped = NEWHUMAN_DEFAULTS[full]
        if path.startswith("prompts."):
            # The settings module keeps the prompt bodies empty on purpose and
            # resolves the built-in text elsewhere; defaults must stay non-empty.
            assert value == ""
            assert isinstance(shipped, str) and shipped.strip()
            continue
        if value != shipped:
            problems.append(
                f"newhuman.{path}: settings default {value!r} != "
                f"DEFAULT_CONFIG {shipped!r}"
            )
    assert not problems, "settings/default drift:\n" + "\n".join(problems)


# --------------------------------------------------------------------------- #
# 5. i18n coverage for every declared newhuman field (four locales)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("locale", LOCALES)
def test_i18n_declares_description_and_hint_for_every_newhuman_field(locale):
    doc = _load_i18n(locale)
    problems = []
    for key, meta in sorted(NEWHUMAN_METADATA.items()):
        node = _i18n_node(doc, meta["group"], meta["section"], key)
        if not isinstance(node, dict):
            problems.append(
                f"{locale}: missing i18n node for {meta['group']}.{meta['section']}.{key}"
            )
            continue
        for attr in ("description", "hint"):
            value = node.get(attr)
            if not isinstance(value, str) or not value.strip():
                problems.append(
                    f"{locale}: {meta['group']}.{meta['section']}.{key}.{attr} "
                    "is missing or empty"
                )
    assert not problems, "incomplete config-metadata i18n:\n" + "\n".join(problems)


def test_i18n_newhuman_subtrees_are_identical_across_locales():
    reference = None
    problems = []
    for locale in LOCALES:
        leaves = _newhuman_i18n_leaves(_load_i18n(locale))
        paths = set(leaves)
        if reference is None:
            reference = paths
            continue
        if paths != reference:
            problems.append(
                f"{locale}: missing {sorted(reference - paths)}, "
                f"extra {sorted(paths - reference)}"
            )
    assert not problems, "newhuman config-metadata i18n drift:\n" + "\n".join(problems)


def test_i18n_has_no_ghost_newhuman_entries():
    problems = []
    for locale in LOCALES:
        doc = _load_i18n(locale)
        for (group, section, field_key), node in sorted(
            _newhuman_i18n_leaves(doc).items()
        ):
            meta = NEWHUMAN_METADATA.get(field_key)
            if meta is None:
                problems.append(
                    f"{locale}: ghost i18n entry for undeclared field "
                    f"{group}.{section}.{field_key}"
                )
            elif (meta["group"], meta["section"]) != (group, section):
                problems.append(
                    f"{locale}: i18n entry {group}.{section}.{field_key} sits "
                    "outside the metadata section "
                    f"{meta['group']}.{meta['section']}"
                )
            elif "description" not in node and "hint" not in node:
                problems.append(f"{locale}: empty i18n entry {field_key}")
    assert not problems, "ghost or misplaced i18n entries:\n" + "\n".join(problems)
