"""G1 publish gate: deterministic rules + reply_guard wiring.

Every case here is a *poisoned model output* observed in production (or a
near-miss of one): the gate must reach its verdict with plain string logic,
without any model, config, network or database.
"""

from types import SimpleNamespace

import pytest

from astrbot.core.message.components import Plain
from astrbot.core.pipeline.publish_gate import (
    DECISION_RELEASE,
    DECISION_REWRITE,
    DECISION_WITHHOLD,
    RULE_DUPLICATE_COLLAPSE,
    RULE_ECHO_CONTEXT,
    RULE_MARKER_LEAK,
    RULE_NOT_A_SENTENCE,
    RULE_PASS,
    RULE_SELF_REFERENCE,
    RULE_SIMILAR_CONTEXT,
    RULE_TOO_LONG,
    RULE_TOO_SHORT,
    GateDecision,
    evaluate_publish_gate,
)
from astrbot.core.pipeline.reply_guard import apply_reply_guard

SCENE_LINE = "[07:57] 看星星~喵：[表情] [Image]"
CHAT_LINES = (
    SCENE_LINE,
    "[07:58] 阿澈：今天的风好舒服啊",
    "[07:59] 小满：要不要一起去楼下走走",
)
NORMAL = "今天下午三点开会，记得带上资料。"
TRAILING_NOTE = (
    "好的，周五下午两点开会，地点在二楼会议室。\n\n"
    "（注：以上是依据群聊记录整理出来的时间安排）"
)
POISON_200 = "好的呀。" * 200
TILDE_RUN = "好的呀~好的呀~好的呀~嗯"


class FakeEvent:
    """Minimal event double: only what apply_reply_guard reads."""

    def __init__(self, user_text: str = "", context_lines=None):
        self.unified_msg_origin = "aiocqhttp:GroupMessage:g1"
        self._user_text = user_text
        self._extra = {}
        if context_lines is not None:
            self._extra["_publish_gate_context_lines"] = list(context_lines)

    def get_message_str(self) -> str:
        return self._user_text

    def get_extra(self, key, default=None):
        return self._extra.get(key, default)

    def set_extra(self, key, value):
        self._extra[key] = value


def _published(result) -> str:
    return "".join(
        getattr(comp, "text", "") or ""
        for comp in result.chain
        if comp.__class__.__name__ == "Plain"
    )


def _guard(text: str, user_text: str = "在吗", context_lines=None):
    result = SimpleNamespace(chain=[Plain(text=text)])
    probe = apply_reply_guard(FakeEvent(user_text, context_lines), result)
    return probe, result


# --------------------------------------------------------------------------
# G1-a: prompt / format marker leak
# --------------------------------------------------------------------------


def test_marker_leak_sim_and_end():
    decision = evaluate_publish_gate("<<<SIM:abc>>>x<<<END:abc>>>")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_MARKER_LEAK
    assert decision.rewritten is None


def test_marker_leak_end_only():
    decision = evaluate_publish_gate("好的。<<<END:abc>>>")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_MARKER_LEAK


def test_marker_leak_bare_tokens():
    for token in ("END:abc", "SIM:someone", "<<<"):
        decision = evaluate_publish_gate(f"好的，我来处理 {token}")
        assert decision.rule == RULE_MARKER_LEAK, token


@pytest.mark.parametrize(
    "header", ["【舞台说明】", "【输出格式】", "【此前确定的人格对话】"]
)
def test_marker_leak_bracketed_headers(header):
    decision = evaluate_publish_gate(f"{header}他笑了笑，然后转身离开。")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_MARKER_LEAK


# --------------------------------------------------------------------------
# G1-b: context repeat
# --------------------------------------------------------------------------


def test_echo_scene_line_verbatim_is_withheld():
    decision = evaluate_publish_gate(SCENE_LINE, context_lines=CHAT_LINES)
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_ECHO_CONTEXT


def test_echo_single_context_line_verbatim_is_withheld():
    decision = evaluate_publish_gate(
        "[07:58] 阿澈：今天的风好舒服啊", context_lines=CHAT_LINES
    )
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_ECHO_CONTEXT


def test_similar_context_line_is_withheld_by_4gram_overlap():
    # Not an exact echo, but every 4-gram comes from line A of the chat.
    decision = evaluate_publish_gate("今天的风好舒服啊", context_lines=CHAT_LINES)
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_SIMILAR_CONTEXT


def test_whole_group_chat_paste_is_withheld():
    decision = evaluate_publish_gate("\n".join(CHAT_LINES), context_lines=CHAT_LINES)
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_ECHO_CONTEXT


def test_exact_echo_of_user_message_is_left_to_the_echo_rule():
    """Echoing the user is governed by the guard's echo rule, not by G1."""
    decision = evaluate_publish_gate("在吗", user_text="在吗？")
    assert decision.decision == DECISION_RELEASE
    assert decision.rule == RULE_PASS


def test_short_reply_is_not_fuzzy_matched_against_context():
    # "晚安" is 2 normalised chars: below the 8-char similarity threshold, and
    # it is not an exact echo of the context line, so it is released.
    decision = evaluate_publish_gate(
        "晚安", context_lines=["[23:10] 阿澈：晚安，明天见"]
    )
    assert decision.decision == DECISION_RELEASE
    assert decision.rule == RULE_PASS


def test_similarity_ignores_punctuation_and_emoji_differences():
    decision = evaluate_publish_gate("今天的风，好舒服啊！！", context_lines=CHAT_LINES)
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_SIMILAR_CONTEXT


def test_short_context_lines_are_ignored_for_similarity():
    decision = evaluate_publish_gate("好的呀好的呀", context_lines=["好呀"])
    assert decision.decision == DECISION_RELEASE


def test_unrelated_reply_passes_even_with_chat_context():
    decision = evaluate_publish_gate(NORMAL, context_lines=CHAT_LINES)
    assert decision.decision == DECISION_RELEASE
    assert decision.rule == RULE_PASS


# --------------------------------------------------------------------------
# G1-c: degenerate repetition
# --------------------------------------------------------------------------


def test_200_identical_sentences_collapse_to_one():
    decision = evaluate_publish_gate(POISON_200)
    assert decision.decision == DECISION_REWRITE
    assert decision.rule == RULE_DUPLICATE_COLLAPSE
    assert decision.rewritten == "好的呀。"


def test_tilde_separated_rerun_is_folded():
    decision = evaluate_publish_gate(TILDE_RUN)
    assert decision.decision == DECISION_REWRITE
    assert decision.rewritten == "好的呀~嗯"


def test_distinct_sentences_are_not_folded():
    text = "".join(f"第{i}段内容不一样。" for i in range(40))
    decision = evaluate_publish_gate(text)
    assert decision.decision == DECISION_RELEASE
    assert decision.rewritten is None


def test_single_sentence_is_not_folded():
    decision = evaluate_publish_gate("好的呀。")
    assert decision.decision == DECISION_RELEASE


# --------------------------------------------------------------------------
# G1-d: shape
# --------------------------------------------------------------------------


def test_pure_punctuation_is_not_a_sentence():
    decision = evaluate_publish_gate("？？？？")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_NOT_A_SENTENCE


def test_only_ellipsis_is_not_a_sentence():
    decision = evaluate_publish_gate("……")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_NOT_A_SENTENCE


def test_only_emoji_is_not_a_sentence():
    decision = evaluate_publish_gate("😀😀😀")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_NOT_A_SENTENCE


def test_empty_and_blank_are_not_a_sentence():
    for text in ("", "   ", "\n\t "):
        decision = evaluate_publish_gate(text)
        assert decision.decision == DECISION_WITHHOLD, repr(text)
        assert decision.rule == RULE_NOT_A_SENTENCE


def test_code_fence_is_not_a_sentence():
    decision = evaluate_publish_gate("```python\nprint(1)\n```")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_NOT_A_SENTENCE


def test_three_line_breaks_are_not_a_sentence():
    decision = evaluate_publish_gate("好的\n收到\n明白\n马上办")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_NOT_A_SENTENCE


def test_two_line_breaks_are_still_allowed():
    decision = evaluate_publish_gate("好的，周五下午两点开会。\n\n（注：地点在二楼）")
    assert decision.decision == DECISION_RELEASE


# --------------------------------------------------------------------------
# G1-e: length
# --------------------------------------------------------------------------


def test_too_short_is_withheld():
    decision = evaluate_publish_gate("嗯")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_TOO_SHORT


def test_too_long_is_withheld():
    decision = evaluate_publish_gate("好" * 2001)
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_TOO_LONG


def test_length_bounds_are_configurable():
    assert evaluate_publish_gate("好的", min_len=3).rule == RULE_TOO_SHORT
    assert evaluate_publish_gate("好的", max_len=1).rule == RULE_TOO_LONG
    assert evaluate_publish_gate("好的", min_len=2, max_len=2).decision == (
        DECISION_RELEASE
    )


# --------------------------------------------------------------------------
# G1-f: self reference
# --------------------------------------------------------------------------


def test_stage_direction_without_brackets_is_self_reference():
    decision = evaluate_publish_gate("舞台说明：他笑了笑，然后转身离开。")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_SELF_REFERENCE


@pytest.mark.parametrize(
    "text",
    [
        "我是 AI，很高兴认识你。",
        "作为一名 AI 助手，我不能这样做。",
        "作为一个AI，我没有个人情感。",
        "接下来模拟一下这个流程的对话内容。",
    ],
)
def test_self_reference_phrases(text):
    decision = evaluate_publish_gate(text)
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_SELF_REFERENCE


# --------------------------------------------------------------------------
# release paths and precedence
# --------------------------------------------------------------------------


def test_normal_sentence_is_released():
    decision = evaluate_publish_gate(NORMAL)
    assert decision.decision == DECISION_RELEASE
    assert decision.rule == RULE_PASS
    assert decision.rewritten is None
    assert decision.released is True
    assert decision.withheld is False


def test_sentence_with_trailing_explanation_is_still_released():
    # A trailing parenthetical note is still a sentence: G1 only blocks
    # markers, debris and repeats, it does not police style.
    decision = evaluate_publish_gate(TRAILING_NOTE, context_lines=CHAT_LINES)
    assert decision.decision == DECISION_RELEASE
    assert decision.rule == RULE_PASS


def test_marker_leak_wins_over_shape_and_length():
    decision = evaluate_publish_gate("<<<SIM:x>>>😀😀😀")
    assert decision.rule == RULE_MARKER_LEAK


def test_shape_wins_over_repetition():
    # Pure punctuation must never be "folded into a sentence".
    decision = evaluate_publish_gate("？？？？？？？？")
    assert decision.decision == DECISION_WITHHOLD
    assert decision.rule == RULE_NOT_A_SENTENCE


def test_empty_context_and_user_are_tolerated():
    decision = evaluate_publish_gate(NORMAL, context_lines=(), user_text="")
    assert decision.decision == DECISION_RELEASE


def test_non_string_context_entries_are_ignored():
    decision = evaluate_publish_gate(NORMAL, context_lines=[None, "", "  "])
    assert decision.decision == DECISION_RELEASE


def test_gate_decision_dataclass_shape():
    decision = GateDecision(DECISION_WITHHOLD, "g1:test", "why")
    assert decision.rewritten is None
    assert decision.withheld is True
    assert decision.released is False
    rewritten = GateDecision(DECISION_REWRITE, "g1:test", "why", "folded")
    assert rewritten.rewritten == "folded"
    assert rewritten.released is True


# --------------------------------------------------------------------------
# reply_guard wiring: the gate is the last door on the outbound path
# --------------------------------------------------------------------------


def test_guard_drops_pure_punctuation_with_gate_rule_in_reason():
    probe, result = _guard("？？？？")
    assert probe["action"] == "drop"
    assert probe["reason"] == RULE_NOT_A_SENTENCE
    assert probe["source"] == f"rule:{RULE_NOT_A_SENTENCE}"
    assert probe["gate_rule"] == RULE_NOT_A_SENTENCE
    assert probe["dropped"] is True
    assert result.chain == []


def test_guard_drops_pasted_scene_line():
    probe, result = _guard(SCENE_LINE, context_lines=CHAT_LINES)
    assert probe["action"] == "drop"
    assert probe["reason"] == RULE_ECHO_CONTEXT
    assert probe["gate_rule"] == RULE_ECHO_CONTEXT
    assert result.chain == []


def test_guard_collapses_200_sentence_poison():
    probe, result = _guard(POISON_200)
    # The old sentence-collapse rule fires first here (same sentence 200x),
    # and its folded text must be the single sentence, never the original.
    assert probe["action"] == "collapse"
    assert probe["reason"] == "dup_removed"
    assert _published(result) == "好的呀。"


def test_guard_releases_normal_reply():
    probe, result = _guard(NORMAL)
    assert probe["action"] == "pass"
    assert probe["source"] == "rule:pass"
    assert probe["gate_rule"] == RULE_PASS
    assert probe["dropped"] is False
    assert result.chain == [Plain(text=NORMAL)]
    assert _published(result) == NORMAL


def test_guard_collapses_reply_folded_by_gate():
    probe, result = _guard(TILDE_RUN)
    assert probe["action"] == "collapse"
    assert probe["reason"] == "duplicate_collapse"
    assert probe["source"] == f"rule:{RULE_DUPLICATE_COLLAPSE}"
    assert probe["gate_rule"] == RULE_DUPLICATE_COLLAPSE
    assert probe["dropped"] is False
    assert _published(result) == "好的呀~嗯"
    assert probe["length"] == len("好的呀~嗯")


def test_guard_gate_not_reached_when_earlier_rule_already_dropped():
    # "empty" drop keeps its own reason; the gate never runs.
    result = SimpleNamespace(chain=[Plain(text="   ")])
    probe = apply_reply_guard(FakeEvent("在吗"), result)
    assert probe["action"] == "pass"
    assert probe["gate_rule"] == ""
    assert probe["source"] == "rule:pass"


def test_guard_drops_marker_leak_reply():
    probe, result = _guard("<<<SIM:abc>>>x<<<END:abc>>>")
    assert probe["action"] == "drop"
    assert probe["reason"] == RULE_MARKER_LEAK
    assert result.chain == []


def test_guard_accepts_event_without_gate_extra_or_message_str():
    class BareEvent:
        unified_msg_origin = "aiocqhttp:GroupMessage:g1"

    result = SimpleNamespace(chain=[Plain(text=NORMAL)])
    probe = apply_reply_guard(BareEvent(), result)
    assert probe["action"] == "pass"
    assert probe["gate_rule"] == RULE_PASS
    assert _published(result) == NORMAL
