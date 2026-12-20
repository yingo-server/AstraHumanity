"""Parse the LLM post-processor output into a decision and a clean reply.

The post-processor is a third-person LLM call that sees the objective notes
(O) and a candidate reply and answers with a JSON object::

    {"decision": "pass" | "rewrite" | "refuse", "text": "...", "reason": "..."}

* ``pass``    — send the candidate unchanged.
* ``rewrite`` — send ``text`` (the cleaned / rewritten reply).
* ``refuse``  — do not send anything.

Parsing is deliberately forgiving about *formatting* (code fences, leading
prose, Chinese decision words), but it is **fail-closed**: when no usable
decision can be recovered, or ``rewrite`` comes without replacement text, the
result is ``refuse`` (``parsed=False`` for the former).  A malformed answer
must never turn into an unchecked release.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum


class Decision(str, Enum):
    PASS = "pass"
    REWRITE = "rewrite"
    REFUSE = "refuse"


_DECISION_ALIASES: dict[str, Decision] = {
    "pass": Decision.PASS,
    "ok": Decision.PASS,
    "allow": Decision.PASS,
    "通过": Decision.PASS,
    "放行": Decision.PASS,
    "rewrite": Decision.REWRITE,
    "clean": Decision.REWRITE,
    "edit": Decision.REWRITE,
    "fix": Decision.REWRITE,
    "重写": Decision.REWRITE,
    "改写": Decision.REWRITE,
    "清洗": Decision.REWRITE,
    "refuse": Decision.REFUSE,
    "deny": Decision.REFUSE,
    "block": Decision.REFUSE,
    "reject": Decision.REFUSE,
    "拒绝": Decision.REFUSE,
    "拦截": Decision.REFUSE,
}


@dataclass
class PostprocessResult:
    """Outcome of one post-processing call."""

    decision: Decision
    text: str
    reason: str = ""
    parsed: bool = True


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)


def _extract_json(raw: str) -> list[dict]:
    """Collect every JSON object found in ``raw`` (fences / prose tolerated)."""
    found: list[dict] = []
    texts: list[str] = []
    for match in _FENCE.finditer(raw):
        texts.append(match.group(1).strip())
    texts.append(raw.strip())
    for text in texts:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            found.append(data)
    # Scan every object in the text (handles prose around / several objects).
    decoder = json.JSONDecoder()
    index = 0
    while True:
        start = raw.find("{", index)
        if start == -1:
            break
        try:
            obj, end = decoder.raw_decode(raw, start)
        except ValueError:
            index = start + 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
            index = end
        else:
            index = start + 1
    return found


def parse_postprocess_result(raw: object, candidate: str) -> PostprocessResult:
    """Turn the post-processor's raw answer into a :class:`PostprocessResult`."""
    if raw is None:
        raw = ""
    if not isinstance(raw, str):
        raw = str(raw)

    for data in _extract_json(raw):
        decision_raw = str(data.get("decision", "")).strip().lower()
        decision = _DECISION_ALIASES.get(decision_raw)
        if decision is None:
            continue
        reason = str(data.get("reason") or "").strip()
        text = str(data.get("text") or "").strip()
        if decision is Decision.REFUSE:
            return PostprocessResult(decision, "", reason)
        if decision is Decision.PASS:
            return PostprocessResult(decision, candidate, reason)
        # rewrite: a rewrite without replacement text is not usable -> refuse.
        if not text:
            return PostprocessResult(
                Decision.REFUSE, "", reason or "rewrite without text"
            )
        return PostprocessResult(decision, text, reason)

    return PostprocessResult(
        Decision.REFUSE, "", "unparsable postprocess output", parsed=False
    )
