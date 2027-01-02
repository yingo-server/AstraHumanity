"""Simulated-line boundary primitives (host-neutral, stdlib only).

A *simulated line* is the candidate utterance a persona would produce inside
the shared chat window.  It is **not** a reply yet: it must be extractable
(by an unforgeable per-turn boundary) and removable before anything is
published (invariants I1/I2).  This module owns the boundary format, the
per-turn nonce (carried through a ContextVar so the stage instruction and the
extraction step agree) and the extraction rules.
"""

from __future__ import annotations

import re
import secrets
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

BOUNDARY_PREFIX = "<<<SIM:"
BOUNDARY_END_PREFIX = "<<<END:"
BOUNDARY_SUFFIX = ">>>"

#: Text fragments that must never leak into a published line.
_META_MARKERS = ("【舞台说明】", "【输出格式】", "【此前确定的人格对话】")

_STRIP_CHARS = "\"'“”‘’「」『』 \t\r\n"

#: A speaker prefix is short (at most this many characters), has no
#: punctuation and is followed by a colon.  Anything longer is prose.
ROLE_PREFIX_MAX_CHARS = 8

#: Colon-terminated openers that look like a speaker prefix but are ordinary
#: prose/guidance ("注意：今天下雨" must stay intact).
NON_ROLE_PREFIXES = frozenset(
    {
        "注意",
        "提示",
        "备注",
        "说明",
        "总结",
        "结论",
        "回答",
        "回复",
        "译文",
        "原文",
        "提示词",
        "舞台说明",
    }
)

_ROLE_PREFIX_PATTERN = (
    rf"^\s*([0-9A-Za-z\u4e00-\u9fff]{{1,{ROLE_PREFIX_MAX_CHARS}}})\s*[:：]\s*"
)
_ROLE_PREFIX = re.compile(_ROLE_PREFIX_PATTERN)

MODES = ("memory", "prompt", "dual_phase")

_current_nonce: ContextVar[str | None] = ContextVar("newhuman_sim_nonce", default=None)

# Any boundary marker (whatever the nonce) is stripped from fallback output.
_ANY_MARKER = re.compile(r"<<<(?:A|SIM|END):[^>]*>>>")

# Blank-line paragraph break in fallback output.
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")


def new_sim_nonce() -> str:
    """Per-turn nonce for the simulated-line boundary."""
    return secrets.token_hex(4)


def begin_marker(nonce: str) -> str:
    return f"{BOUNDARY_PREFIX}{nonce}{BOUNDARY_SUFFIX}"


def end_marker(nonce: str) -> str:
    return f"{BOUNDARY_END_PREFIX}{nonce}{BOUNDARY_SUFFIX}"


def sim_format_instruction(nonce: str) -> str:
    """Instruction text that asks the model to fence its simulated line."""
    return (
        f"【输出格式】把这一句话放在 {begin_marker(nonce)} 与 {end_marker(nonce)} "
        "之间；两个标记之外不要输出任何内容。"
    )


def set_sim_nonce(nonce: str | None) -> None:
    """Bind the current turn's nonce (called when the persona is applied)."""
    _current_nonce.set(nonce or None)


def get_sim_nonce() -> str | None:
    return _current_nonce.get()


def clear_sim_nonce() -> None:
    _current_nonce.set(None)


def resolve_sim_nonce(event: Any = None) -> str | None:
    """Current turn's nonce: ContextVar first, then the event's ``_sim_nonce``.

    The ContextVar covers the common path (same task); the event extra keeps the
    nonce reachable when the response guard runs in another task.
    """
    nonce = _current_nonce.get()
    if nonce:
        return nonce
    getter = getattr(event, "get_extra", None)
    if callable(getter):
        try:
            value = getter("_sim_nonce")
        except Exception:
            return None
        return str(value) if value else None
    return None


@dataclass(frozen=True)
class SimExtraction:
    """Result of pulling the simulated line out of a raw model output."""

    ok: bool
    text: str
    reason: str = ""
    bounded: bool = False


def _strip_wrapping(text: str) -> str:
    value = text.strip()
    while len(value) >= 2 and value[0] in _STRIP_CHARS and value[-1] in _STRIP_CHARS:
        value = value[1:-1].strip()
    return value


def _has_meta(text: str) -> bool:
    return any(marker in text for marker in _META_MARKERS)


def strip_role_prefix(text: str) -> str:
    """Drop a speaker prefix (``小林：``) but keep ordinary prose.

    The prefix must be short, punctuation-free and not one of the known
    non-name openers (``NON_ROLE_PREFIXES``); otherwise the text is returned
    unchanged.
    """
    match = _ROLE_PREFIX.match(text)
    if match is None:
        return text
    name = match.group(1)
    if name in NON_ROLE_PREFIXES:
        return text
    return text[match.end() :].lstrip()


def _fallback_candidate(text: str) -> str:
    """Best-effort line when the model wrote no boundary.

    Only the **last non-empty paragraph** is kept (prose before it is
    explanation, not the utterance), and leading guidance lines that end with a
    colon (``台词如下：``) are dropped.
    """
    paragraphs = [part.strip() for part in _PARAGRAPH_BREAK.split(text) if part.strip()]
    if not paragraphs:
        return ""
    candidate = paragraphs[-1]
    lines = candidate.split("\n")
    while lines and lines[0].strip().endswith((":", "：")):
        lines.pop(0)
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).strip()


def extract_simulated_line(raw: Any, nonce: str | None) -> SimExtraction:
    """Pull the simulated line out of a raw model output.

    Primary path: the line sits between this turn's boundary markers.
    Fallback path (no boundary): the last non-empty paragraph is taken as the
    line — the probe flags it as ``unbounded`` so it stays visible.  Empty or
    meta-leaking output is never a valid line.
    """
    text = str(raw or "")
    if not text.strip():
        return SimExtraction(False, "", "empty")

    if nonce:
        begin, end = begin_marker(nonce), end_marker(nonce)
        start = text.find(begin)
        stop = text.find(end, start + len(begin)) if start >= 0 else -1
        if start >= 0 and stop > start:
            inner = _strip_wrapping(text[start + len(begin) : stop])
            if not inner:
                return SimExtraction(False, "", "empty", bounded=True)
            if _has_meta(inner):
                return SimExtraction(False, "", "meta_leak", bounded=True)
            return SimExtraction(True, inner, "", bounded=True)
        if start >= 0 and stop < 0:
            return SimExtraction(False, "", "unterminated", bounded=True)

    # Stray boundary markers from another nonce must never reach the output.
    candidate = _ANY_MARKER.sub("", text)
    candidate = _strip_wrapping(candidate)
    if _has_meta(candidate):
        return SimExtraction(False, "", "meta_leak")
    candidate = _fallback_candidate(candidate)
    candidate = strip_role_prefix(candidate).strip()
    candidate = _strip_wrapping(candidate)
    if not candidate:
        return SimExtraction(False, "", "empty")
    return SimExtraction(True, candidate, "unbounded", bounded=False)
