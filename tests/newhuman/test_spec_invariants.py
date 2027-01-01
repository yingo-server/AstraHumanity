"""Spec invariants (I1–I8) that can be checked without a live model.

Each test names the invariant it guards; see review-2027-01/03/3.3.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.newhuman.models import PersonaContext, PersonaMessage
from astrbot.core.newhuman.render import (
    STAGE_INSTRUCTION,
    render_chat_memory_turns,
    render_chat_stage_instruction,
)
from astrbot.core.newhuman.simulation import (
    begin_marker,
    clear_sim_nonce,
    end_marker,
    extract_simulated_line,
    set_sim_nonce,
)

NONCE = "0a1b2c3d"


def _persona() -> PersonaContext:
    return PersonaContext(
        persona_id="p1",
        name="小林",
        messages=[
            PersonaMessage(role="user", content="说话要短", seq=1),
            PersonaMessage(role="assistant", content="好的，我记住了。", seq=2),
        ],
    )


def test_i4_persona_never_enters_the_system_prompt():
    prompt = render_chat_stage_instruction(_persona(), sim_nonce=NONCE)
    assert prompt.startswith("你在推演的是「小林」。")
    assert STAGE_INSTRUCTION in prompt
    assert "说话要短" not in prompt
    assert "我记住了" not in prompt
    assert begin_marker(NONCE) in prompt


def test_i2_memory_turns_are_flagged_not_saved():
    turns = render_chat_memory_turns(_persona())
    assert turns and all(turn["_no_save"] is True for turn in turns)


def test_i1_i7_unusable_line_never_surfaces_as_text():
    """A line that cannot be extracted is empty, never the raw wire format."""
    for raw, reason in (
        (f"{begin_marker(NONCE)}   {end_marker(NONCE)}", "empty"),
        ("【舞台说明】x", "meta_leak"),
        (f"{begin_marker(NONCE)}半句", "unterminated"),
        ("", "empty"),
    ):
        result = extract_simulated_line(raw, NONCE)
        assert result.ok is False, raw
        assert result.reason == reason
        assert result.text == ""


@pytest.mark.asyncio
async def test_i1_published_text_equals_extracted_text():
    from astrbot.core.newhuman.response_guard import SimulationResponseGuard

    set_sim_nonce(NONCE)
    try:
        raw = f"草稿{begin_marker(NONCE)}记得带伞。{end_marker(NONCE)}尾注"
        response = SimpleNamespace(role="assistant", completion_text=raw)
        outcome = await SimulationResponseGuard().process_response(
            SimpleNamespace(event=None), response
        )
    finally:
        clear_sim_nonce()

    assert outcome.blocked is False
    assert response.completion_text == "记得带伞。"
