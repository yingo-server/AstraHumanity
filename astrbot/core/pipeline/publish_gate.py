"""Deterministic publish gate (G1): the model-independent hard door.

The gate decides, with pure string logic (no model, no network, no config,
no database), whether an outbound reply text may leave the pipeline:

* ``release``  - the text survives every deterministic check and may be sent.
* ``rewrite``  - the text is a degenerate repetition; a folded variant is
  returned in :attr:`GateDecision.rewritten` and may be sent instead.
* ``withhold`` - the text must not be sent at all.

Spec v2 §5.2 requires G1 to be a *deterministic* gate that never fails open:
it is the last line of defence behind whatever the model produced, so every
rule must be cheap, total (never raises on odd input) and reproducible.

This module is deliberately stdlib-only (no ``astrbot`` imports) so it can be
used from any layer (pipeline, tests, ad-hoc tooling) without dragging in the
heavy runtime or creating import cycles.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

#: The text may be published as-is.
DECISION_RELEASE = "release"
#: The text may be published only after applying ``GateDecision.rewritten``.
DECISION_REWRITE = "rewrite"
#: The text must not be published.
DECISION_WITHHOLD = "withhold"

#: Rule ids (``g1:<slug>``) - stable strings, safe to count/aggregate on.
RULE_PASS = "g1:pass"
RULE_MARKER_LEAK = "g1:marker_leak"
RULE_ECHO_CONTEXT = "g1:echo_context"
RULE_SIMILAR_CONTEXT = "g1:similar_context"
RULE_DUPLICATE_COLLAPSE = "g1:duplicate_collapse"
RULE_NOT_A_SENTENCE = "g1:not_a_sentence"
RULE_TOO_SHORT = "g1:too_short"
RULE_TOO_LONG = "g1:too_long"
RULE_SELF_REFERENCE = "g1:self_reference"

#: G1-a: prompt / format scaffolding that leaked into the reply.
_MARKER_LEAK_RE = re.compile(
    r"<<<|SIM:|END:|【舞台说明】|【输出格式】|【此前确定的人格对话】"
)

#: G1-f: the model talking about its own stage directions / nature.
_SELF_REFERENCE_RE = re.compile(
    r"舞台说明|模拟|我是\s*AI|作为一名\s*AI|作为一个\s*AI",
    re.IGNORECASE,
)

#: G1-b: normalisation used for "is this the same text?" comparisons.
_STRIP_RE = re.compile(r"[\s\W_]+", re.UNICODE)

#: G1-c: sentence split (delimiters kept on the preceding sentence).
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?.~…\n])")

#: _GRAM below is a character 4-gram (G1-b similarity).
_GRAM = 4


@dataclass
class GateDecision:
    """One publish-gate verdict.

    Attributes:
        decision: ``release`` | ``rewrite`` | ``withhold``.
        rule: Rule id that decided (e.g. ``g1:echo_context``).
        reason: Short human readable explanation (for logs / dashboards).
        rewritten: Folded text for ``rewrite``; ``None`` otherwise.
    """

    decision: str
    rule: str
    reason: str
    rewritten: str | None = None

    @property
    def withheld(self) -> bool:
        """True when the text must not be published."""
        return self.decision == DECISION_WITHHOLD

    @property
    def released(self) -> bool:
        """True when the text may be published (possibly after rewriting)."""
        return self.decision in (DECISION_RELEASE, DECISION_REWRITE)


def _norm(value: str) -> str:
    """Lower-case ``value`` with whitespace / punctuation / emoji removed."""
    return _STRIP_RE.sub("", value or "").lower()


def _grams(value: str) -> set[str]:
    """Character 4-grams of an already-normalised string."""
    if len(value) < _GRAM:
        return set()
    return {value[i : i + _GRAM] for i in range(len(value) - _GRAM + 1)}


def _normalized_or_none(value: str) -> str | None:
    norm = _norm(value)
    return norm or None


def _repeated_sentence_ratio(text: str) -> tuple[str, float]:
    """Fold *consecutive* identical sentences and report the kept ratio.

    Returns ``(folded_text, kept_ratio)`` where ``kept_ratio`` is
    ``kept_sentences / original_sentences`` (``1.0`` when there is nothing to
    fold, i.e. fewer than two sentences).
    """
    segments = [seg for seg in _SENT_SPLIT_RE.split(text) if seg.strip()]
    if len(segments) < 2:
        return text, 1.0
    kept: list[str] = []
    last_norm: str | None = None
    for seg in segments:
        norm = _norm(seg)
        if norm and norm == last_norm:
            continue
        kept.append(seg)
        if norm:
            last_norm = norm
    folded = "".join(kept).strip()
    if not folded:
        folded = text.strip()
    ratio = len(kept) / len(segments)
    return folded, ratio


def _withhold(rule: str, reason: str) -> GateDecision:
    return GateDecision(DECISION_WITHHOLD, rule, reason)


def evaluate_publish_gate(
    text: str,
    *,
    context_lines: Sequence[str] = (),
    user_text: str = "",
    max_len: int = 2000,
    min_len: int = 2,
) -> GateDecision:
    """Run every deterministic G1 rule against an outbound ``text``.

    Args:
        text: The candidate reply text (plain text only, no markup).
        context_lines: Lines the model was given as context (scene lines,
            recent group chat, ...).  A reply that reproduces them verbatim or
            almost verbatim is a repeat, not an answer.  When two or more
            lines are supplied their joined block is compared as well, so
            pasting the whole chat transcript back is caught too.
        user_text: The triggering user message.  An exact (normalised) echo of
            it is withheld; *fuzzy* echoing of the user is intentionally left
            to the configurable reply-guard echo rule.
        max_len: Maximum length after whitespace removal.
        min_len: Minimum length after whitespace removal.

    Returns:
        A :class:`GateDecision`.  Never raises for odd input.
    """
    raw = text if isinstance(text, str) else ("" if text is None else str(text))
    stripped = raw.strip()
    compact = re.sub(r"\s+", "", raw)

    # G1-a: prompt / format scaffolding leaked into the reply.
    leak = _MARKER_LEAK_RE.search(raw)
    if leak:
        return _withhold(
            RULE_MARKER_LEAK, f"marker leaked into reply: {leak.group(0)!r}"
        )

    # G1-f: the model narrating its own stage directions / nature.
    self_ref = _SELF_REFERENCE_RE.search(raw)
    if self_ref:
        return _withhold(
            RULE_SELF_REFERENCE, f"self reference in reply: {self_ref.group(0)!r}"
        )

    # G1-d: shape - it must look like a sentence, not debris.
    if not stripped:
        return _withhold(RULE_NOT_A_SENTENCE, "empty reply")
    if not any(ch.isalnum() for ch in stripped):
        return _withhold(
            RULE_NOT_A_SENTENCE, "no letter, digit or CJK character in reply"
        )
    if stripped.startswith("```") and stripped.endswith("```") and len(stripped) >= 6:
        return _withhold(RULE_NOT_A_SENTENCE, "reply is wrapped in a code fence")
    if raw.count("\n") >= 3:
        return _withhold(RULE_NOT_A_SENTENCE, "reply has 3+ line breaks")

    # G1-e: length.
    if len(compact) < min_len:
        return _withhold(
            RULE_TOO_SHORT, f"reply shorter than {min_len} chars after strip"
        )
    if len(compact) > max_len:
        return _withhold(
            RULE_TOO_LONG, f"reply longer than {max_len} chars after strip"
        )

    # G1-b: context echo (exact, then 4-gram similarity).
    lines = [line for line in (context_lines or ()) if isinstance(line, str)]
    if len(lines) >= 2:
        # The whole transcript is a comparison source as well: a reply that
        # pastes the entire block back is the "整段群聊复读" failure mode.
        lines.append("\n".join(lines))
    sources: list[tuple[str, str]] = []
    for idx, line in enumerate(lines):
        norm_line = _normalized_or_none(line)
        if norm_line:
            sources.append((f"context[{idx}]", norm_line))
    # ``user_text`` is deliberately NOT part of the corpus: echoing the user
    # message is owned by the reply guard's echo rule and its ``echo_action``
    # switch (pass/drop).  Withholding it here unconditionally would silently
    # override that switch.

    cand = _norm(raw)
    if cand:
        for label, norm_src in sources:
            if cand == norm_src:
                return _withhold(RULE_ECHO_CONTEXT, f"reply repeats {label} verbatim")
        # Fuzzy match only against the supplied context (not the user
        # message): echoing the user is governed by the reply-guard echo rule
        # and its ``echo_action`` switch, which an unconditional fuzzy match
        # here would silently override.
        cand_grams = _grams(cand)
        if len(cand) >= 8 and cand_grams:
            for label, norm_src in sources:
                if len(norm_src) < 8:
                    continue
                src_grams = _grams(norm_src)
                if not src_grams:
                    continue
                overlap = len(cand_grams & src_grams) / len(cand_grams)
                if overlap >= 0.8:
                    return _withhold(
                        RULE_SIMILAR_CONTEXT,
                        f"reply overlaps {label} 4-grams by {overlap:.2f}",
                    )

    # G1-c: degenerate repetition -> fold, or release when nothing folds.
    folded, ratio = _repeated_sentence_ratio(raw)
    if ratio < 0.6 and folded != stripped:
        return GateDecision(
            DECISION_REWRITE,
            RULE_DUPLICATE_COLLAPSE,
            f"only {ratio:.2f} of sentences are distinct ({folded!r})",
            folded,
        )

    return GateDecision(DECISION_RELEASE, RULE_PASS, "all deterministic checks passed")
