"""Parse the LLM post-processor output into a decision and a clean reply.

The post-processor is a third-person LLM call that sees the objective notes
(O) and a candidate reply and answers with a JSON object::

    {"decision": "pass" | "rewrite" | "refuse", "text": "...", "reason": "..."}

* ``pass``    — send the candidate unchanged.
* ``rewrite`` — send ``text`` (the cleaned / rewritten reply).
* ``refuse``  — do not send anything.

Parsing is deliberately forgiving: code fences, leading prose and Chinese
decision words are accepted.  When nothing can be parsed the candidate is
passed through unchanged and ``parsed`` is False so callers can log it.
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


def _extract_json(raw: str) -> dict | None:
    """Find the first JSON object in ``raw`` (code fences / prose tolerated)."""
    candidates: list[str] = []
    for match in _FENCE.finditer(raw):
        candidates.append(match.group(1).strip())
    candidates.append(raw.strip())
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start : end + 1])
    for text in candidates:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    return None


def parse_postprocess_result(raw: str, candidate: str) -> PostprocessResult:
    """Turn the post-processor's raw answer into a :class:`PostprocessResult`."""
    data = _extract_json(raw or "")
    if data is None:
        return PostprocessResult(Decision.PASS, candidate, "unparsed", parsed=False)

    decision_raw = str(data.get("decision", "")).strip().lower()
    decision = _DECISION_ALIASES.get(decision_raw)
    if decision is None:
        return PostprocessResult(Decision.PASS, candidate, "unknown decision", parsed=False)

    reason = str(data.get("reason") or "").strip()
    text = str(data.get("text") or "").strip()

    if decision is Decision.REFUSE:
        return PostprocessResult(decision, "", reason)
    if decision is Decision.PASS:
        return PostprocessResult(decision, candidate, reason)
    # rewrite: fall back to the candidate when no replacement was supplied
    return PostprocessResult(decision, text or candidate, reason)
