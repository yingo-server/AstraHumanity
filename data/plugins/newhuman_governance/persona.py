"""Pure persona derivation (RFC-0001 I1 / I12).

The persona is never edited in place.  Every turn rebuilds an immutable
``PersonaState`` from the operator dialogue.  Classification is deliberately
clause-initial: "要下雨了" (it will rain) and "你在干嘛" (what are you doing)
are NOT constraints or facts, while "不要骂人" and "他叫小王" are.

Style samples only come from genuinely delivered member statements (I12);
drill/failed/partial/refused entries are ignored here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DRILL = "[演练]"

# A clause begins at string start or right after sentence/clause punctuation.
_CLAUSE = re.compile(r"(?:^|[。！？；，、\s])")
_PROHIBIT = re.compile(r"(?:不要|别|不准|禁止|不能|不许|避免|never|don'?t|no\s)", re.I)
_IMPERATIVE = re.compile(r"(?:请|必须|记得|尽量|总是|始终|应该|keep|always|must)", re.I)
# Declarative fact: a short subject before a copula/verb, and not a question.
_FACT = re.compile(
    r"^[^，。！？?]{1,20}(?:是|叫|叫做|住在|任职于|任职|喜欢|来自|is|are|was)\s*[^？?]",
    re.I,
)

# Roles that legitimately contribute constraints/facts to the operator dialogue.
_SOURCE_ROLES = frozenset({"operator", "system", "user"})
_STYLE_ROLES = frozenset({"member", "assistant", "bot"})


@dataclass(frozen=True)
class DialogueEntry:
    """One operator-dialogue line (the derive input shape)."""

    id: str = ""
    session_id: str = ""
    role: str = "system"
    text: str = ""
    memo_id: str | None = None
    turn_id: str = ""
    created_at: str = ""
    # ``published`` is the authoritative signal that a line is a genuine,
    # successfully delivered member statement eligible for style sampling.
    published: bool = False
    drill: bool = False


@dataclass(frozen=True)
class PersonaState:
    constraints: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    style_samples: list[str] = field(default_factory=list)
    mode: str = "chat"
    sender: str = ""
    situation: list[str] = field(default_factory=list)


def _clean(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _clause_initial(text: str) -> bool:
    for match in _CLAUSE.finditer(text):
        tail = text[match.end() :]
        if _PROHIBIT.match(tail) or _IMPERATIVE.match(tail):
            return True
    return False


def _is_fact(text: str) -> bool:
    if text.endswith(("？", "?")):
        return False
    return bool(_FACT.match(text))


def _classify(text: str) -> str:
    if _clause_initial(text):
        return "constraint"
    if _is_fact(text):
        return "fact"
    return "note"


def _dedupe(texts: list[str], limit: int) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in texts:
        text = _clean(value)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
            if len(result) >= limit:
                break
    return result


def derive(
    dialogue: list[DialogueEntry],
    *,
    mode: str = "chat",
    sender: str = "",
    situation: list[str] | None = None,
) -> PersonaState:
    """Derive a fresh persona state from governed dialogue entries.

    Walks newest-first so newer constraints/facts win, then restores stable
    order and applies hard caps (constraints <=6, facts <=4, style <=3).
    """
    constraints_rev: list[str] = []
    facts_rev: list[str] = []
    styles_rev: list[str] = []

    for entry in reversed(dialogue):
        text = _clean(entry.text)
        if not text or text.startswith(DRILL) or entry.drill:
            continue
        if entry.role in _SOURCE_ROLES:
            kind = _classify(text)
            if kind == "constraint" and text not in constraints_rev and len(constraints_rev) < 6:
                constraints_rev.append(text)
            elif kind == "fact" and text not in facts_rev and len(facts_rev) < 4:
                facts_rev.append(text)
        if entry.role in _STYLE_ROLES and entry.published:
            if text not in styles_rev and len(styles_rev) < 3:
                styles_rev.append(text)

    return PersonaState(
        constraints=list(reversed(constraints_rev)),
        facts=list(reversed(facts_rev)),
        style_samples=_dedupe(list(reversed(styles_rev)), 3),
        mode=mode,
        sender=_clean(sender),
        situation=_dedupe(list(situation or []), 5),
    )
