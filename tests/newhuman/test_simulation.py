"""Simulated-line boundary and extraction (spec step 2)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.newhuman.simulation import (
    NON_ROLE_PREFIXES,
    ROLE_PREFIX_MAX_CHARS,
    begin_marker,
    end_marker,
    extract_simulated_line,
    new_sim_nonce,
    sim_format_instruction,
    strip_role_prefix,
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


def test_role_prefix_is_stripped_only_for_short_speaker_names():
    assert strip_role_prefix("小林：那我也去。") == "那我也去。"
    # At the limit it is still a speaker name.
    at_limit = "一" * ROLE_PREFIX_MAX_CHARS + "：好。"
    assert strip_role_prefix(at_limit) == "好。"
    # Longer than ROLE_PREFIX_MAX_CHARS characters: prose, not a speaker name.
    long_prefix = "一" * (ROLE_PREFIX_MAX_CHARS + 1) + "：好。"
    assert strip_role_prefix(long_prefix) == long_prefix
    # Punctuation inside the prefix disqualifies it as a name.
    assert strip_role_prefix("小-林：好。") == "小-林：好。"
    assert strip_role_prefix("小 林：好。") == "小 林：好。"


@pytest.mark.parametrize("prefix", sorted(NON_ROLE_PREFIXES))
def test_non_role_prefixes_are_never_stripped(prefix):
    raw = f"{prefix}：内容"
    assert strip_role_prefix(raw) == raw
    result = extract_simulated_line(raw, NONCE)
    assert result.ok is True
    assert result.bounded is False
    assert result.reason == "unbounded"
    assert result.text == raw


def test_guidance_colon_opener_is_kept_whole():
    # 缺陷 #7: 正常开头的冒号前文字不是角色名。
    assert extract_simulated_line("注意：今天下雨", NONCE).text == "注意：今天下雨"
    assert extract_simulated_line("提示：x", NONCE).text == "提示：x"


def test_fallback_keeps_only_last_paragraph():
    # 缺陷 #6: 多段输出里只有最后一段才是台词。
    raw = "好的，我来演这一句：\n\n先想一下语气。\n\n那我也去。"
    result = extract_simulated_line(raw, NONCE)
    assert result.ok is True
    assert result.bounded is False
    assert result.reason == "unbounded"
    assert result.text == "那我也去。"
    assert "语气" not in result.text


def test_fallback_drops_guidance_line_before_the_line():
    raw = "台词如下：\n\n小林：那我也去。"
    assert extract_simulated_line(raw, NONCE).text == "那我也去。"


def test_fallback_drops_inline_colon_lead_in_within_last_paragraph():
    raw = "台词：\n那我也去。"
    assert extract_simulated_line(raw, NONCE).text == "那我也去。"


def test_fallback_guidance_only_output_is_empty():
    result = extract_simulated_line("台词：", NONCE)
    assert result.ok is False
    assert result.reason == "empty"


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
@pytest.mark.parametrize(
    "raw, expected_reason",
    [
        (_wrapped("   "), "simulation:empty"),
        ("【舞台说明】我在推演", "simulation:meta_leak"),
        (f"前言{begin_marker(NONCE)}半句话", "simulation:unterminated"),
    ],
)
async def test_simulation_guard_fail_reason_names_the_failure(raw, expected_reason):
    """缺陷 #8: fail-closed 保留，但 reason 要能区分失败类型。"""
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(role="assistant", completion_text=raw)
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is True
    assert outcome.reason.startswith("simulation:")
    assert outcome.reason == expected_reason
    assert response.completion_text == ""


@pytest.mark.asyncio
async def test_simulation_guard_publishes_unbounded_line():
    """缺陷 #6: 回退（unbounded）仍是成功，只取最后一段。"""
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    set_sim_nonce(NONCE)
    try:
        response = SimpleNamespace(
            role="assistant",
            completion_text="好的，我先说明一下语气：\n\n小林：那我也去。",
        )
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is False
    assert outcome.reason == "simulated"
    assert response.completion_text == "那我也去。"


@pytest.mark.asyncio
async def test_simulation_guard_records_outcome_with_reason(monkeypatch):
    """缺陷 #8: 事实记录的 outcome 区分 ok/fail，并带上 reason。"""
    from astrbot.core.newhuman import simulation as sim
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce, set_sim_nonce

    recorded: list[dict] = []

    async def _fake_record_sim_fact(**kwargs):
        recorded.append(kwargs)

    monkeypatch.setattr(sim, "record_sim_fact", _fake_record_sim_fact)

    set_sim_nonce(NONCE)
    try:
        ok_response = SimpleNamespace(
            role="assistant", completion_text=_wrapped("好。")
        )
        await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), ok_response
        )
        fail_response = SimpleNamespace(role="assistant", completion_text="   ")
        await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), fail_response
        )
    finally:
        clear_sim_nonce()

    assert [fact["outcome"] for fact in recorded] == ["ok", "fail"]
    assert recorded[0]["reason"] == ""
    assert recorded[1]["reason"] == "empty"
    assert recorded[0]["bounded"] is True
    assert recorded[1]["bounded"] is False


@pytest.mark.asyncio
async def test_simulation_guard_is_inactive_without_nonce():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard
    from astrbot.core.newhuman.simulation import clear_sim_nonce

    clear_sim_nonce()
    assert SimulationResponseGuard.is_active(None, None) is False


def test_resolve_sim_nonce_reads_event_extra_when_context_is_empty():
    from astrbot.core.newhuman.simulation import clear_sim_nonce
    from astrbot.core.sim_boundary import resolve_sim_nonce

    clear_sim_nonce()
    event = SimpleNamespace(
        get_extra=lambda key: NONCE if key == "_sim_nonce" else None
    )
    assert resolve_sim_nonce(event) == NONCE
    assert resolve_sim_nonce(None) is None
