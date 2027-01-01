"""Host-neutral, token-based context budgets (standard library only).

Character budgets cannot bound a prompt: one CJK character costs roughly one
token, while English prose or code costs roughly four characters per token, so
the same "8000 characters" is about 8000 tokens of Chinese but only about 2000
tokens of English.  Under a 16k context window a character budget therefore
still overflows for Chinese-heavy chats.

This module estimates token counts without depending on any tokenizer (no
third-party imports, usable from the persona layer and from unit tests): the
estimate is intentionally coarse and only meant for budgeting/truncation.
"""

from __future__ import annotations

ELLIPSIS = "…"

#: Estimate constants.  CJK ideographs/kana/hangul are counted as ~1 token per
#: character; everything else (ASCII, Latin text, code, punctuation, spaces) as
#: ~4 characters per token.  These are rough heuristics, not a tokenizer: real
#: tokenizers land within a factor of ~1.5 for mixed Chinese/English text and
#: are usually worse (more tokens) for punctuation- and code-heavy content.
CJK_TOKENS_PER_CHAR = 1.0
OTHER_CHARS_PER_TOKEN = 4

# Integer accounting: one token is 4 units, a CJK character costs 4 units and
# any other character costs 1 unit, so sums stay exact until the final ceil.
_UNITS_PER_TOKEN = 4
_CJK_UNITS = 4
_OTHER_UNITS = 1

_CJK_RANGES: tuple[tuple[int, int], ...] = (
    (0x1100, 0x11FF),  # Hangul Jamo
    (0x2E80, 0x2EFF),  # CJK radicals supplement
    (0x3000, 0x303F),  # CJK symbols and punctuation
    (0x3040, 0x30FF),  # Hiragana + Katakana
    (0x3100, 0x312F),  # Bopomofo
    (0x3130, 0x318F),  # Hangul compatibility Jamo
    (0x31C0, 0x31EF),  # CJK strokes
    (0x3200, 0x32FF),  # Enclosed CJK letters and months
    (0x3400, 0x4DBF),  # CJK unified ideographs extension A
    (0x4E00, 0x9FFF),  # CJK unified ideographs
    (0xA960, 0xA97F),  # Hangul Jamo extended-A
    (0xAC00, 0xD7AF),  # Hangul syllables
    (0xF900, 0xFAFF),  # CJK compatibility ideographs
    (0xFE30, 0xFE4F),  # CJK compatibility forms
    (0xFF00, 0xFFEF),  # Halfwidth and fullwidth forms
    (0x20000, 0x2FA1F),  # CJK extensions B..F + compatibility supplement
)


def _char_units(char: str) -> int:
    """Cost of one character in quarter-token units."""
    code = ord(char)
    for low, high in _CJK_RANGES:
        if low <= code <= high:
            return _CJK_UNITS
    return _OTHER_UNITS


def _text_units(text: str) -> int:
    """Cost of a whole string in quarter-token units (exact, no rounding)."""
    return sum(_char_units(char) for char in text)


def _units_to_tokens(units: int) -> int:
    return (units + _UNITS_PER_TOKEN - 1) // _UNITS_PER_TOKEN


def estimate_tokens(text: str) -> int:
    """Estimate the token count of ``text`` (coarse, tokenizer-free).

    CJK characters count as 1 token each; every other character counts as a
    quarter token, rounded up over the whole string.  The empty string costs
    zero tokens.  This is a heuristic for budgeting, not a billing-grade count.
    """
    if not text:
        return 0
    return _units_to_tokens(_text_units(str(text)))


def _check_keep(keep: str) -> None:
    if keep not in ("head", "tail"):
        raise ValueError(f"keep must be 'head' or 'tail', got {keep!r}")


def fit_text_to_tokens(text: str, max_tokens: int, *, keep: str = "tail") -> str:
    """Trim ``text`` so its estimated token count fits ``max_tokens``.

    ``keep="tail"`` keeps the end of the text (most recent content, e.g. a
    trailing chat log); ``keep="head"`` keeps the beginning.  When trimming is
    needed an ellipsis marks the cut side.  A budget that cannot hold even the
    ellipsis yields the empty string, and a non-positive budget always yields
    the empty string.  Text already inside the budget is returned unchanged.
    """
    _check_keep(keep)
    if max_tokens <= 0:
        return ""
    source = str(text or "")
    if not source:
        return ""
    if estimate_tokens(source) <= max_tokens:
        return source

    reserve = _text_units(ELLIPSIS)
    budget_units = max_tokens * _UNITS_PER_TOKEN - reserve
    if budget_units < 0:
        return ""

    chars = source if keep == "head" else source[::-1]
    kept: list[str] = []
    used = 0
    for char in chars:
        cost = _char_units(char)
        if used + cost > budget_units:
            break
        kept.append(char)
        used += cost
    if not kept:
        return ""
    if keep == "head":
        return "".join(kept) + ELLIPSIS
    # ``kept`` was collected from the end backwards: restore the reading order.
    return ELLIPSIS + "".join(reversed(kept))


def fit_lines_to_tokens(
    lines: list[str], max_tokens: int, *, keep: str = "tail"
) -> list[str]:
    """Drop whole lines until the joined block fits the token budget.

    ``keep="tail"`` (default) drops the oldest lines first and keeps the most
    recent ones — the shape group chat sync needs; ``keep="head"`` drops from
    the end instead.  A non-positive budget yields an empty list.  When the
    single surviving line is still over budget it is trimmed with
    :func:`fit_text_to_tokens` on the kept side, so the result always fits.
    """
    _check_keep(keep)
    items = [str(line) for line in (lines or ())]
    if max_tokens <= 0 or not items:
        return []

    # Newlines between lines are part of the joined block's cost.
    total = sum(_text_units(line) for line in items) + max(0, len(items) - 1)
    budget_units = max_tokens * _UNITS_PER_TOKEN
    if keep == "tail":
        start = 0
        while start < len(items) - 1 and total > budget_units:
            total -= _text_units(items[start]) + 1
            start += 1
        kept = items[start:]
    else:
        end = len(items)
        while end > 1 and total > budget_units:
            end -= 1
            total -= _text_units(items[end]) + 1
        kept = items[:end]

    if len(kept) == 1:
        # The drop loop stops at one line; recompute its cost exactly.
        total = _text_units(kept[0])
    if total > budget_units:
        # Only possible for a single line that is over budget on its own.
        trimmed = fit_text_to_tokens(kept[0], max_tokens, keep=keep)
        return [trimmed] if trimmed else []
    return kept
