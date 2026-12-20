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
    """Parse the whole answer or any fenced code block (no free text scanning)."""
    texts = [raw.strip()]
    for match in _FENCE.finditer(raw):
        texts.append(match.group(1).strip())
    found: list[dict] = []
    for text in texts:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            found.append(data)
    return found


def parse_postprocess_result(raw: object, candidate: str) -> PostprocessResult:
    """Turn the post-processor's raw answer into a :class:`PostprocessResult`."""
    if raw is None:
        raw = ""
    if not isinstance(raw, str):
        raw = str(raw)

    # A decision-looking object outside a whole-JSON output / JSON fence means
    # the model mixed prose/example JSON with the real answer.  Never pick one
    # of them blindly; treat it as unparsable (fail closed).
    whole_ok = False
    try:
        whole_data = json.loads(raw.strip())
        whole_ok = isinstance(whole_data, dict)
    except (ValueError, TypeError):
        whole_ok = False
    if not whole_ok:
        leftover = _FENCE.sub("", raw)
        if re.search(r'\{\s*"decision"\s*:', leftover):
            return PostprocessResult(
                Decision.REFUSE,
                "",
                "decision outside JSON fence",
                parsed=False,
            )

    decisions: list[tuple[Decision, dict]] = []
    for data in _extract_json(raw):
        decision_raw = str(data.get("decision", "")).strip().lower()
        decision = _DECISION_ALIASES.get(decision_raw)
        if decision is not None:
            decisions.append((decision, data))

    if not decisions:
        return PostprocessResult(
            Decision.REFUSE, "", "unparsable postprocess output", parsed=False
        )
    distinct = {decision for decision, _ in decisions}
    if len(distinct) > 1:
        return PostprocessResult(
            Decision.REFUSE, "", "conflicting postprocess decisions", parsed=False
        )
    payloads = {
        json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
        for _, data in decisions
    }
    if len(payloads) > 1:
        return PostprocessResult(
            Decision.REFUSE, "", "conflicting postprocess payloads", parsed=False
        )

    decision, data = decisions[0]
    raw_reason = data.get("reason")
    reason = raw_reason.strip() if isinstance(raw_reason, str) else ""
    if decision is Decision.REFUSE:
        return PostprocessResult(decision, "", reason)
    if decision is Decision.PASS:
        return PostprocessResult(decision, candidate, reason)
    # rewrite: the replacement must be a non-empty string (never str() a
    # structured value into Python repr and send that to the user).
    raw_text = data.get("text")
    text = raw_text.strip() if isinstance(raw_text, str) else ""
    if not text:
        return PostprocessResult(
            Decision.REFUSE, "", reason or "rewrite without text"
        )
    return PostprocessResult(decision, text, reason)
