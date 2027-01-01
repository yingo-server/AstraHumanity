"""Token-based context budget helpers (stdlib only, tokenizer-free)."""

from astrbot.core.context_budget import (
    ELLIPSIS,
    estimate_tokens,
    fit_lines_to_tokens,
    fit_text_to_tokens,
)


def test_estimate_tokens_empty_string_is_zero():
    assert estimate_tokens("") == 0


def test_estimate_tokens_counts_cjk_as_one_token_per_char():
    assert estimate_tokens("你好") == 2
    assert estimate_tokens("这是一段中文聊天记录") == 10
    # A CJK-heavy line costs far more than its character-per-token latin twin.
    assert estimate_tokens("中" * 400) == 400
    assert estimate_tokens("a" * 400) == 100


def test_estimate_tokens_counts_latin_as_four_chars_per_token():
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2  # rounded up
    assert estimate_tokens("hello world") == 3  # 11 chars -> ceil(11/4)


def test_estimate_tokens_mixes_cjk_and_latin():
    # 2 CJK tokens (8 units) + 3 latin chars (3 units) -> ceil(11/4) == 3
    assert estimate_tokens("中文abc") == 3


def test_fit_text_returns_unchanged_when_within_budget():
    text = "短文本 within budget"
    assert fit_text_to_tokens(text, 100) == text
    assert estimate_tokens(text) <= 100


def test_fit_text_tail_keeps_the_end():
    text = "最早的话" + "中间" * 20 + "最后一句"
    out = fit_text_to_tokens(text, 8, keep="tail")
    assert out.startswith(ELLIPSIS)
    assert out.endswith("最后一句")
    assert "最早的话" not in out
    assert estimate_tokens(out) <= 8


def test_fit_text_head_keeps_the_beginning():
    text = "开头第一句" + "中间" * 20 + "结尾"
    out = fit_text_to_tokens(text, 8, keep="head")
    assert out.endswith(ELLIPSIS)
    assert out.startswith("开头第一句")
    assert "结尾" not in out
    assert estimate_tokens(out) <= 8


def test_fit_text_rejects_unknown_keep_side():
    try:
        fit_text_to_tokens("abc", 4, keep="middle")
    except ValueError:
        return
    raise AssertionError("expected ValueError for unsupported keep side")


def test_fit_text_tiny_budget_yields_empty_or_truncated():
    assert fit_text_to_tokens("中文内容", 0) == ""
    assert fit_text_to_tokens("中文内容", -5) == ""
    # One token only fits the ellipsis, never a CJK character.
    tiny = fit_text_to_tokens("中文内容", 1)
    assert estimate_tokens(tiny) <= 1
    assert tiny in ("", ELLIPSIS)
    # Latin (default keep="tail"): 1 token == 4 units minus the 1-unit
    # ellipsis -> the last 3 characters are kept.
    assert fit_text_to_tokens("abcdefgh", 1) == ELLIPSIS + "fgh"
    assert fit_text_to_tokens("abcdefgh", 1, keep="head") == "abc" + ELLIPSIS
    assert estimate_tokens(fit_text_to_tokens("abcdefgh", 1)) == 1


def test_fit_lines_drops_oldest_lines_first():
    lines = ["第一行" * 5, "第二行" * 5, "第三行" * 5]
    kept = fit_lines_to_tokens(lines, 30, keep="tail")
    assert kept == ["第三行" * 5]
    # The newest line survives, the oldest is gone.
    kept_two = fit_lines_to_tokens(lines, 40, keep="tail")
    assert kept_two == ["第二行" * 5, "第三行" * 5]
    assert estimate_tokens("\n".join(kept_two)) <= 40


def test_fit_lines_keeps_everything_when_within_budget():
    lines = ["a", "b", "c"]
    assert fit_lines_to_tokens(lines, 100) == lines


def test_fit_lines_head_side_drops_newest_lines():
    lines = ["最早的一条" * 3, "最新的一条" * 3]
    kept = fit_lines_to_tokens(lines, 20, keep="head")
    assert kept == ["最早的一条" * 3]


def test_fit_lines_edge_cases():
    assert fit_lines_to_tokens([], 100) == []
    assert fit_lines_to_tokens(["x"], 0) == []
    assert fit_lines_to_tokens(["x"], -3) == []
    # One oversized line is trimmed on the kept side instead of blowing the
    # budget or being dropped entirely.
    trimmed = fit_lines_to_tokens(["超长一行" * 50], 6)
    assert len(trimmed) == 1
    assert estimate_tokens(trimmed[0]) <= 6
    assert trimmed[0].startswith(ELLIPSIS)
    assert trimmed[0].endswith("行")
    # A budget too small for even one CJK character plus the ellipsis yields [].
    assert fit_lines_to_tokens(["中文"], 1) == []
