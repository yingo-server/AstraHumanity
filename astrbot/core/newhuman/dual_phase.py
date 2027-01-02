"""Dual-phase same-window simulation: the A block, then the SIM block.

One request, one window, one nonce.  The model first writes this turn's
persona digest (the "just generated" memory A) inside ``<<<A:nonce>>>`` …
``<<<END:nonce>>>`` and then, in the same completion, continues into the
simulated line inside ``<<<SIM:nonce>>>`` … ``<<<END:nonce>>>``.

Neither block is ever history:

* the A block is *data* (this turn's memory) — it is returned to the caller
  and never published;
* the SIM block goes on to the existing guard pipeline, which owns the
  extraction rules (:func:`astrbot.core.sim_boundary.extract_simulated_line`)
  and the fail-closed policy.

This module is pure (stdlib + ``sim_boundary``) so it can be unit-tested
without a host.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from astrbot.core.sim_boundary import (
    SimExtraction,
    begin_marker,
    end_marker,
    extract_simulated_line,
)

A_BOUNDARY_PREFIX = "<<<A:"
A_BOUNDARY_SUFFIX = ">>>"

#: Meta markers a persona digest must never carry (that would be prompt leakage).
A_META_MARKERS = ("【舞台说明】", "【输出格式】")

#: Nonce-tolerant block patterns: real models often invent their own nonce.
_GENERIC_A = re.compile(r"<<<A:[^>]*>>>(.*?)<<<END:[^>]*>>>", re.S)
_GENERIC_SIM = re.compile(r"<<<SIM:[^>]*>>>(.*?)<<<END:[^>]*>>>", re.S)
_GENERIC_A_OPEN = re.compile(r"<<<A:[^>]*>>>")
_GENERIC_SIM_OPEN = re.compile(r"<<<SIM:[^>]*>>>")


def a_begin_marker(nonce: str) -> str:
    """Opening marker of the persona-digest (A) block."""
    return f"{A_BOUNDARY_PREFIX}{nonce}{A_BOUNDARY_SUFFIX}"


def a_end_marker(nonce: str) -> str:
    """Closing marker of the A block (same shape as the SIM block's)."""
    return end_marker(nonce)


def format_dual_phase_instruction(nonce: str) -> str:
    """Output-format section for the two blocks, in fixed order, one nonce.

    Lives here (not in ``render``) so the stage text and the parser agree on
    the exact markers; ``render.render_dual_phase_stage_instruction`` calls it.
    """
    return "\n".join(
        [
            "【输出格式】这一回合只输出两段，顺序固定，两段用同一个随机串：",
            f"1. 先写这一回合的人格提要：第三人称，写清这位人格是谁、说话习惯、忌讳；"
            f"只写提要，不写解释；放在 {a_begin_marker(nonce)} 与 {end_marker(nonce)} 之间。",
            f"2. 紧接着在同一窗口续写接下来会冒出来的那一句话：只写这一句话本身，"
            f"不要写角色名，不要加引号或代码块，不要解释，不要旁白；"
            f"放在 {begin_marker(nonce)} 与 {end_marker(nonce)} 之间。",
            "两段之间允许换行；除这两段之外不要输出任何其它内容。",
        ]
    )


@dataclass(frozen=True)
class DualPhaseParse:
    """Outcome of splitting one dual-phase completion into its two blocks."""

    a_ok: bool
    a_text: str
    a_reason: str
    sim: SimExtraction


def _locate_a(text: str, nonce: str) -> tuple[bool, str, str, int]:
    """Split the A block out; return ``(a_ok, a_text, a_reason, tail_start)``.

    ``tail_start`` is where the SIM block may legitimately begin: right after
    the A block's closing marker, so a SIM marker quoted *inside* A cannot be
    mistaken for the utterance.  A missing/unterminated A block is reported as
    ``unbounded``; a bounded but blank one as ``empty``; a bounded one carrying
    stage meta text as ``meta_leak``.
    """
    begin, end = a_begin_marker(nonce), end_marker(nonce)
    start = text.find(begin)
    if start < 0:
        # Nonce-tolerant fallback: accept a labelled block with any nonce.
        m = _GENERIC_A.search(text)
        if m is None:
            return False, "", "unbounded", 0
        inner = m.group(1).strip()
        tail = m.end()
        if not inner:
            return False, "", "empty", tail
        if any(marker in inner for marker in A_META_MARKERS):
            return False, "", "meta_leak", tail
        return True, inner, "", tail
    stop = text.find(end, start + len(begin))
    if stop < 0:
        return False, "", "unbounded", start + len(begin)
    inner = text[start + len(begin) : stop].strip()
    tail_start = stop + len(end)
    if not inner:
        return False, "", "empty", tail_start
    if any(marker in inner for marker in A_META_MARKERS):
        return False, "", "meta_leak", tail_start
    return True, inner, "", tail_start


def parse_dual_phase_output(raw: object, nonce: str | None) -> DualPhaseParse:
    """Parse one dual-phase completion into its A block and its SIM block.

    The SIM extraction keeps the five-way verdict of
    :func:`extract_simulated_line` (bounded / unbounded / empty / unterminated /
    meta_leak), but it is scanned **after** the A block, and a SIM marker that
    appears *before* the A block means the two-phase order was broken:
    ``sim.ok=False, sim.reason="order"``.
    """
    text = str(raw or "")
    if not text.strip():
        return DualPhaseParse(False, "", "empty", SimExtraction(False, "", "empty"))
    if not nonce:
        # Without a per-turn nonce neither block can be trusted: fail closed.
        return DualPhaseParse(False, "", "empty", SimExtraction(False, "", "empty"))

    a_ok, a_text, a_reason, tail_start = _locate_a(text, nonce)

    a_start = text.find(a_begin_marker(nonce))
    first_sim = text.find(begin_marker(nonce))
    if a_start >= 0 and 0 <= first_sim < a_start:
        # The utterance was written before the digest: broken order, unusable.
        sim = SimExtraction(False, "", "order", bounded=False)
    else:
        ga = _GENERIC_A_OPEN.search(text)
        gs = _GENERIC_SIM_OPEN.search(text)
        if ga is not None and gs is not None and gs.start() < ga.start():
            sim = SimExtraction(False, "", "order", bounded=False)
        else:
            sim = extract_simulated_line(text[tail_start:], nonce)
            if sim.reason in ("unbounded", "empty") or not sim.ok:
                # Nonce-tolerant fallback: a labelled SIM block with any nonce,
                # scanned only after the A block.
                m = _GENERIC_SIM.search(text, tail_start)
                if m is not None:
                    inner = m.group(1).strip()
                    if inner and not any(x in inner for x in A_META_MARKERS):
                        sim = SimExtraction(True, inner, "", bounded=True)

    # Strict two-block rule: once the model opened an A block in this window,
    # a SIM block that is not properly bounded means the format was broken —
    # accepting its text as "unbounded" would publish the A block itself
    # (v1's failure mode: "镜水析谬。在啊……").
    a_present = (text.find(a_begin_marker(nonce)) >= 0) or (
        _GENERIC_A_OPEN.search(text) is not None
    )
    if a_present and sim.ok and not sim.bounded:
        sim = SimExtraction(False, "", "unbounded", bounded=False)

    return DualPhaseParse(a_ok=a_ok, a_text=a_text, a_reason=a_reason, sim=sim)
