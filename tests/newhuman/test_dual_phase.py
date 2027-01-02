"""v2 dual-phase same-window simulation: A block then SIM block, one nonce."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.newhuman.dual_phase import (
    a_begin_marker,
    format_dual_phase_instruction,
    parse_dual_phase_output,
)
from astrbot.core.newhuman.models import PersonaContext
from astrbot.core.newhuman.render import (
    CHAT_CONTEXT_MODE_DUAL_PHASE,
    DUAL_PHASE_STAGE_INSTRUCTION,
    render_dual_phase_stage_instruction,
)
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore
from astrbot.core.sim_boundary import begin_marker, end_marker

NONCE = "a1b2c3d4"

A_TEXT = "小林：话少、爱用短句、忌提家庭；说话直，不带客套。"


def _a(text: str = A_TEXT, nonce: str = NONCE) -> str:
    return f"{a_begin_marker(nonce)}{text}{end_marker(nonce)}"


def _sim(text: str = "那我也去。", nonce: str = NONCE) -> str:
    return f"{begin_marker(nonce)}{text}{end_marker(nonce)}"


def _raw(a_text: str = A_TEXT, sim_text: str = "那我也去。") -> str:
    return f"{_a(a_text)}\n{_sim(sim_text)}"


class _Event:
    """Minimal event stand-in carrying extras."""

    def __init__(self, extras: dict | None = None) -> None:
        self.extras = dict(extras or {})

    def get_extra(self, key, default=None):
        return self.extras.get(key, default)

    def set_extra(self, key, value) -> None:
        self.extras[key] = value


# --------------------------------------------------------------------------
# parse
# --------------------------------------------------------------------------


def test_parse_normal_two_blocks():
    parsed = parse_dual_phase_output(_raw(), NONCE)
    assert parsed.a_ok is True
    assert parsed.a_text == A_TEXT
    assert parsed.a_reason == ""
    assert parsed.sim.ok is True
    assert parsed.sim.bounded is True
    assert parsed.sim.text == "那我也去。"


def test_parse_keeps_five_way_sim_verdict_for_unbounded_output():
    # No SIM boundary at all: the existing fallback semantics still apply.
    parsed = parse_dual_phase_output(f"{_a()}\n那我也去。", NONCE)
    assert parsed.a_ok is True
    assert parsed.sim.ok is True
    assert parsed.sim.bounded is False
    assert parsed.sim.reason == "unbounded"
    assert parsed.sim.text == "那我也去。"


def test_parse_sim_unterminated_keeps_existing_reason():
    raw = f"{_a()}\n{begin_marker(NONCE)}半句话"
    parsed = parse_dual_phase_output(raw, NONCE)
    assert parsed.a_ok is True
    assert parsed.sim.ok is False
    assert parsed.sim.reason == "unterminated"


def test_parse_empty_a_block_is_not_ok():
    parsed = parse_dual_phase_output(_raw(a_text="   "), NONCE)
    assert parsed.a_ok is False
    assert parsed.a_text == ""
    assert parsed.a_reason == "empty"
    # The line itself is still extracted.
    assert parsed.sim.ok is True
    assert parsed.sim.text == "那我也去。"


def test_parse_missing_a_block_is_unbounded():
    parsed = parse_dual_phase_output(_sim(), NONCE)
    assert parsed.a_ok is False
    assert parsed.a_reason == "unbounded"
    assert parsed.sim.ok is True


def test_parse_unterminated_a_block_is_unbounded():
    parsed = parse_dual_phase_output(f"{a_begin_marker(NONCE)}写了一半的提要", NONCE)
    assert parsed.a_ok is False
    assert parsed.a_reason == "unbounded"


def test_parse_a_block_meta_leak_is_rejected():
    parsed = parse_dual_phase_output(_raw(a_text="【舞台说明】你在推演……"), NONCE)
    assert parsed.a_ok is False
    assert parsed.a_text == ""
    assert parsed.a_reason == "meta_leak"
    assert parsed.sim.ok is True


def test_parse_a_block_output_format_leak_is_rejected():
    parsed = parse_dual_phase_output(_raw(a_text="【输出格式】照抄格式"), NONCE)
    assert parsed.a_ok is False
    assert parsed.a_reason == "meta_leak"


def test_parse_sim_before_a_block_is_order_failure():
    """SIM written before the A block breaks the two-phase order."""
    raw = f"{_sim('抢跑的台词')}\n{_a()}"
    parsed = parse_dual_phase_output(raw, NONCE)
    assert parsed.sim.ok is False
    assert parsed.sim.reason == "order"
    assert parsed.sim.text == ""


def test_parse_sim_marker_nested_in_a_text_is_not_taken_as_the_line():
    """A text may quote the SIM marker; extraction starts after the A block."""
    nested = f"提要里引用了 {begin_marker(NONCE)}标记{end_marker(NONCE)} 这个词"
    raw = _raw(a_text=nested, sim_text="真正的台词")
    parsed = parse_dual_phase_output(raw, NONCE)
    assert parsed.a_ok is True
    assert parsed.sim.ok is True
    assert parsed.sim.bounded is True
    assert parsed.sim.text == "真正的台词"
    assert "标记" not in parsed.sim.text


def test_parse_nested_sim_without_outer_sim_is_not_published_as_line():
    """Only a SIM marker inside A: there is no utterance to publish."""
    nested = f"提要里引用了 {begin_marker(NONCE)}标记{end_marker(NONCE)}"
    parsed = parse_dual_phase_output(_raw(a_text=nested, sim_text=""), NONCE)
    assert parsed.a_ok is True
    assert parsed.sim.ok is False


def test_parse_empty_input_fails_both_blocks():
    for raw in ("", "   ", None):
        parsed = parse_dual_phase_output(raw, NONCE)
        assert parsed.a_ok is False
        assert parsed.a_reason == "empty"
        assert parsed.sim.ok is False
        assert parsed.sim.reason == "empty"


def test_parse_without_nonce_fails_closed():
    parsed = parse_dual_phase_output(_raw(), None)
    assert parsed.a_ok is False
    assert parsed.sim.ok is False


def test_parse_foreign_nonce_blocks_are_accepted_by_label():
    """Models often invent their own nonce; the labelled blocks still parse."""
    raw = _raw(a_text=A_TEXT[:5], sim_text="台词").replace(NONCE, "ffff0000")
    parsed = parse_dual_phase_output(raw, NONCE)
    assert parsed.a_ok is True
    assert parsed.a_text == A_TEXT[:5]
    assert parsed.sim.ok is True
    assert parsed.sim.bounded is True
    assert parsed.sim.text == "台词"


def test_parse_foreign_nonce_sim_before_a_is_order_violation():
    raw = "<<<SIM:ffff>>>>台词<<<END:ffff>>>\n<<<A:ffff>>>>提要<<<END:ffff>>>"
    parsed = parse_dual_phase_output(raw, NONCE)
    assert parsed.sim.ok is False
    assert parsed.sim.reason == "order"


# --------------------------------------------------------------------------
# render / instruction
# --------------------------------------------------------------------------


def test_format_instruction_names_both_markers_with_same_nonce():
    text = format_dual_phase_instruction(NONCE)
    assert a_begin_marker(NONCE) in text
    assert begin_marker(NONCE) in text
    assert text.count(end_marker(NONCE)) >= 2


def test_dual_phase_stage_instruction_carries_no_persona_content():
    persona = PersonaContext(
        persona_id="p1",
        name="小林",
        messages=[],  # old A is never rendered into the dual-phase system prompt
    )
    prompt = render_dual_phase_stage_instruction(persona, NONCE)
    assert prompt.startswith("你在推演的是「小林」。")
    assert DUAL_PHASE_STAGE_INSTRUCTION in prompt
    assert a_begin_marker(NONCE) in prompt
    assert begin_marker(NONCE) in prompt
    assert "【输出格式】" in prompt


# --------------------------------------------------------------------------
# guard
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_guard_active_in_dual_mode_and_publishes_only_the_line():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    event = _Event({"_sim_nonce": NONCE, "_chat_dual_phase": True})
    set_sim_nonce(NONCE)
    try:
        assert SimulationResponseGuard.is_active(None, event) is True
        response = SimpleNamespace(role="assistant", completion_text=_raw())
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is False
    assert outcome.reason == "simulated"
    # Only the line is published; the digest never reaches the completion text.
    assert response.completion_text == "那我也去。"
    assert A_TEXT not in response.completion_text
    assert event.get_extra("_dual_phase_a") == A_TEXT


@pytest.mark.asyncio
async def test_guard_dual_mode_blocks_when_order_is_broken():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    event = _Event({"_sim_nonce": NONCE, "_chat_dual_phase": True})
    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(
            role="assistant", completion_text=f"{_sim('抢跑')}\n{_a()}"
        )
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is True
    assert outcome.reason == "simulation:order"
    assert response.completion_text == ""
    assert event.get_extra("_dual_phase_a") is None


@pytest.mark.asyncio
async def test_guard_dual_mode_blocks_unusable_line_and_keeps_no_digest():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    event = _Event({"_sim_nonce": NONCE, "_chat_dual_phase": True})
    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(
            role="assistant", completion_text=f"{_a()}\n{_sim('   ')}"
        )
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is True
    assert response.completion_text == ""
    assert event.get_extra("_dual_phase_a") is None


@pytest.mark.asyncio
async def test_guard_dual_mode_bad_a_still_publishes_a_good_line():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    event = _Event({"_sim_nonce": NONCE, "_chat_dual_phase": True})
    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(
            role="assistant", completion_text=_raw(a_text="【舞台说明】泄漏")
        )
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is False
    assert response.completion_text == "那我也去。"
    assert event.get_extra("_dual_phase_a") is None


@pytest.mark.asyncio
async def test_guard_memory_mode_keeps_the_old_single_block_path():
    """Non-dual turns must keep using extract_simulated_line only."""
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    event = _Event({"_sim_nonce": NONCE})
    set_sim_nonce(NONCE)
    try:
        assert SimulationResponseGuard.is_active(None, event) is True
        response = SimpleNamespace(role="assistant", completion_text=_raw())
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event), response
        )
    finally:
        clear_sim_nonce()

    # Without the dual flag the raw text is not split into two blocks: the
    # digest is not stored and the SIM block is extracted as before.
    assert outcome.blocked is False
    assert event.get_extra("_dual_phase_a") is None
    assert "<<<" not in response.completion_text


@pytest.mark.asyncio
async def test_guard_records_dual_phase_fields_in_fact(monkeypatch):
    from astrbot.core.newhuman import simulation as sim
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    recorded: list[dict] = []

    async def _fake_record_sim_fact(**kwargs):
        recorded.append(kwargs)

    monkeypatch.setattr(sim, "record_sim_fact", _fake_record_sim_fact)
    event = _Event({"_sim_nonce": NONCE, "_chat_dual_phase": True})
    set_sim_nonce(NONCE)
    try:
        await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event),
            SimpleNamespace(role="assistant", completion_text=_raw()),
        )
        await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event),
            SimpleNamespace(role="assistant", completion_text=_raw(a_text="")),
        )
    finally:
        clear_sim_nonce()

    assert recorded[0]["a_ok"] is True
    assert recorded[0]["a_chars"] == len(A_TEXT)
    assert recorded[1]["a_ok"] is False
    assert recorded[1]["a_chars"] == 0


# --------------------------------------------------------------------------
# manager
# --------------------------------------------------------------------------


class _ModeACM:
    def __init__(self, mode: str, persona_id: str = "p1") -> None:
        self.mode = mode
        self.persona_id = persona_id

    def get_conf(self, umo=None):
        return {
            "agent": {
                "runtime": "astrbot",
                "config": {"persona": {"persona_id": self.persona_id}},
            },
            "newhuman": {"chat_context_mode": self.mode},
        }


def _manager(tmp_path, acm):
    from astrbot.core.newhuman.manager import NewPersonaManager

    store = SQLitePersonaStore(str(tmp_path / "data_v4.db"))
    return NewPersonaManager(store=store, acm=acm)


@pytest.mark.asyncio
async def test_manager_dual_phase_prompt_and_no_history(tmp_path):
    acm = _ModeACM(CHAT_CONTEXT_MODE_DUAL_PHASE)
    mgr = _manager(tmp_path, acm)
    await mgr.initialize()
    await mgr.create_persona("p1")
    await mgr.append_requirement(
        "p1", "说话要短", reply_text="好的，我记住了。", objective_text="说话简短。"
    )

    persona_id, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona_id == "p1"
    assert persona is not None
    nonce = persona["_sim_nonce"]
    assert nonce
    prompt = persona["prompt"]
    # Same nonce in both markers, and the two blocks are named in the format.
    assert a_begin_marker(nonce) in prompt
    assert begin_marker(nonce) in prompt
    assert prompt.count(end_marker(nonce)) >= 2
    assert DUAL_PHASE_STAGE_INSTRUCTION in prompt
    # The old A body never enters the system prompt.
    assert "说话要短" not in prompt
    assert "我记住了" not in prompt
    # A is not replayed as prior turns either.
    assert persona["_chat_memory_turns"] == []
    assert persona["_chat_dual_phase"] is True


@pytest.mark.asyncio
async def test_manager_dual_phase_applies_to_default_persona(tmp_path):
    from astrbot.core.newhuman.manager import SYSTEM_DEFAULT_PERSONA_ID

    acm = _ModeACM(CHAT_CONTEXT_MODE_DUAL_PHASE, persona_id=SYSTEM_DEFAULT_PERSONA_ID)
    mgr = _manager(tmp_path, acm)
    await mgr.initialize()

    persona_id, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona_id == SYSTEM_DEFAULT_PERSONA_ID
    nonce = persona["_sim_nonce"]
    assert nonce
    assert persona["prompt"] == render_dual_phase_stage_instruction(
        PersonaContext(
            persona_id=SYSTEM_DEFAULT_PERSONA_ID, name=SYSTEM_DEFAULT_PERSONA_ID
        ),
        nonce,
    )
    assert persona["_chat_memory_turns"] == []
    assert persona["_chat_dual_phase"] is True


@pytest.mark.asyncio
async def test_manager_dual_phase_survives_context_failure(tmp_path, monkeypatch):
    acm = _ModeACM(CHAT_CONTEXT_MODE_DUAL_PHASE)
    mgr = _manager(tmp_path, acm)
    await mgr.initialize()
    await mgr.create_persona("p1")

    async def _boom(_persona_id):
        raise RuntimeError("persona store unavailable")

    monkeypatch.setattr(mgr.service, "get_persona", _boom)
    _, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona is not None
    assert persona["_sim_nonce"]
    assert a_begin_marker(persona["_sim_nonce"]) in persona["prompt"]
    assert persona["_chat_memory_turns"] == []
    assert persona["_chat_dual_phase"] is True


@pytest.mark.asyncio
async def test_manager_memory_mode_has_no_dual_flag(tmp_path):
    acm = _ModeACM("memory")
    mgr = _manager(tmp_path, acm)
    await mgr.initialize()
    await mgr.create_persona("p1")

    _, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    assert persona is not None
    assert "_chat_dual_phase" not in persona
    assert a_begin_marker(persona["_sim_nonce"]) not in persona["prompt"]
    assert persona["_chat_memory_turns"] == []


@pytest.mark.asyncio
async def test_manager_dual_persona_flows_through_the_guard(tmp_path):
    """End to end: manager nonce → completion → guard publishes the line only."""
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    acm = _ModeACM(CHAT_CONTEXT_MODE_DUAL_PHASE)
    mgr = _manager(tmp_path, acm)
    await mgr.initialize()
    await mgr.create_persona("p1")

    _, persona, _ = await mgr.resolve_selected_persona(
        umo="qq:GroupMessage:1", platform_name="qq_official"
    )
    nonce = persona["_sim_nonce"]
    event = _Event(
        {
            "_sim_nonce": nonce,
            "_chat_dual_phase": bool(persona.get("_chat_dual_phase")),
        }
    )
    raw = f"{a_begin_marker(nonce)}{A_TEXT}{end_marker(nonce)}\n{begin_marker(nonce)}好。{end_marker(nonce)}"
    set_sim_nonce(nonce)
    try:
        response = SimpleNamespace(role="assistant", completion_text=raw)
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=event), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is False
    assert response.completion_text == "好。"
    assert event.get_extra("_dual_phase_a") == A_TEXT


def test_host_persona_sets_the_dual_phase_flag_from_the_persona_dict():
    """``apply_persona`` must forward the flag; the host module needs the ``mcp``
    dependency, so the wiring is asserted on the source (like the config
    consistency tests do)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    src = (
        root / "astrbot" / "core" / "astr_agent_runtime" / "main_agent" / "persona.py"
    ).read_text(encoding="utf-8")
    assert 'event.set_extra("_chat_dual_phase"' in src
    assert 'persona.get("_chat_dual_phase")' in src
    assert 'event.set_extra("_dual_phase_a", None)' in src
