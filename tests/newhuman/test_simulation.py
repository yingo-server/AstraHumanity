"""Simulated-line boundary and extraction (spec step 2)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.newhuman.simulation import (
    begin_marker,
    end_marker,
    extract_simulated_line,
    new_sim_nonce,
    sim_format_instruction,
)

NONCE = "a1b2c3d4"


def _wrapped(inner: str, nonce: str = NONCE) -> str:
    return f"{begin_marker(nonce)}{inner}{end_marker(nonce)}"


def test_format_instruction_names_both_markers():
    text = sim_format_instruction(NONCE)
    assert begin_marker(NONCE) in text
    assert end_marker(NONCE) in text


def test_nonce_is_hex_and_varies():
    a, b = new_sim_nonce(), new_sim_nonce()
    assert len(a) == 8 and a != b


def test_extract_bounded_line():
    result = extract_simulated_line(_wrapped('  "今天谁请客？" '), NONCE)
    assert result.ok is True
    assert result.bounded is True
    assert result.text == "今天谁请客？"
    assert result.reason == ""


def test_extract_bounded_ignores_surrounding_noise():
    raw = f"好的，这是台词：\n{_wrapped('我请。')}\n（完）"
    result = extract_simulated_line(raw, NONCE)
    assert result.ok and result.text == "我请。"


def test_extract_bounded_empty_line():
    result = extract_simulated_line(_wrapped("   "), NONCE)
    assert result.ok is False
    assert result.reason == "empty"
    assert result.bounded is True


def test_extract_unterminated_boundary_fails():
    result = extract_simulated_line(f"前言{begin_marker(NONCE)}半句话", NONCE)
    assert result.ok is False
    assert result.reason == "unterminated"


def test_extract_without_boundary_falls_back_and_strips_role_prefix():
    result = extract_simulated_line("小林：那我也去。", NONCE)
    assert result.ok is True
    assert result.bounded is False
    assert result.reason == "unbounded"
    assert result.text == "那我也去。"


def test_extract_fallback_strips_foreign_markers():
    other = "ffff0000"
    result = extract_simulated_line(_wrapped("别的话", other), NONCE)
    assert result.ok is True
    assert "<<<" not in result.text
    assert result.text == "别的话"


def test_extract_meta_leak_is_rejected():
    result = extract_simulated_line("【舞台说明】你在推演……", NONCE)
    assert result.ok is False
    assert result.reason == "meta_leak"


def test_extract_empty_or_none_is_rejected():
    assert extract_simulated_line("", NONCE).reason == "empty"
    assert extract_simulated_line(None, NONCE).reason == "empty"


def test_nonce_context_roundtrip():
    from astrbot.core.newhuman.simulation import (
        clear_sim_nonce,
        get_sim_nonce,
        set_sim_nonce,
    )

    set_sim_nonce(NONCE)
    try:
        assert get_sim_nonce() == NONCE
    finally:
        clear_sim_nonce()
    assert get_sim_nonce() is None


@pytest.mark.asyncio
async def test_simulation_guard_extracts_and_publishes_line():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(role="assistant", completion_text=_wrapped("好。"))
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is False
    assert response.completion_text == "好。"


@pytest.mark.asyncio
async def test_simulation_guard_blocks_unusable_line():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(
            role="assistant", completion_text="【舞台说明】我在推演"
        )
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is True
    assert "meta_leak" in outcome.reason
    assert response.completion_text == ""


@pytest.mark.asyncio
async def test_simulation_guard_is_inactive_without_nonce():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce

    clear_sim_nonce()
    assert SimulationResponseGuard.is_active(None, None) is False


def test_resolve_sim_nonce_reads_event_extra_when_context_is_empty():
    from astrbot.core.sim_boundary import resolve_sim_nonce
    from astrbot.core.newhuman.simulation import clear_sim_nonce

    clear_sim_nonce()
    event = SimpleNamespace(
        get_extra=lambda key: NONCE if key == "_sim_nonce" else None
    )
    assert resolve_sim_nonce(event) == NONCE
    assert resolve_sim_nonce(None) is None
