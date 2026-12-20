"""Data model of the NewHuman dynamic persona layer.

A persona is no longer a static prompt.  It is:

* **A — the persona context**: the conversation the operator had *with* the
  persona while shaping it (requirements from the operator + replies from the
  persona).  It is read/written during persona creation and only read (never
  modified) during role-play.
* **O — objective notes**: for every new requirement round in A, a short
  third-person statement that summarises what was asked.  O never enters the
  main context; it is fed to the post-processor as review criteria.

Three static prompt templates (see :mod:`.prompts`) frame the model at each
stage and may be overridden per persona.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"


@dataclass
class PersonaMessage:
    """One message of the persona's main context (A)."""

    role: str  # ROLE_USER (the operator's requirement) | ROLE_ASSISTANT (the persona)
    content: str
    seq: int = 0
    created_at: str = ""


@dataclass
class PersonaObjective:
    """Short third-person note summarising one requirement round (O)."""

    text: str
    round_index: int = 0
    seq: int = 0
    created_at: str = ""


@dataclass
class PersonaContext:
    """A persona = a conversation context (A) + objective notes (O)."""

    persona_id: str
    name: str = ""
    messages: list[PersonaMessage] = field(default_factory=list)
    objectives: list[PersonaObjective] = field(default_factory=list)
    # Optional per-persona overrides of the three static prompts (None -> global).
    base_prompt: str | None = None
    chat_prefix_prompt: str | None = None
    postprocess_prompt: str | None = None
    created_at: str = ""
    updated_at: str = ""
    # Legacy persona attributes kept for host compatibility (folder, tools, ...).
    extra: dict[str, Any] = field(default_factory=dict)

    def next_message_seq(self) -> int:
        return max((m.seq for m in self.messages), default=0) + 1

    def next_objective_seq(self) -> int:
        return max((o.seq for o in self.objectives), default=0) + 1
