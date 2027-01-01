"""Dynamic persona backend's response guard adapter.

Registers the opt-in persona post-processor with AstrBot's generic
``response_guard`` extension point, so the host agent runtime never imports
this package directly.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from astrbot.core.astr_agent_runtime.response_guard import (
    ResponseGuardOutcome,
    register_response_guard,
)

from .postprocess import Decision
from .postprocess_hook import is_postprocess_enabled, postprocess_agent_response

_guard_instance: PersonaResponseGuard | None = None
_sim_guard_instance: SimulationResponseGuard | None = None


class PersonaResponseGuard:
    """Bridges the dynamic persona reviewer into the host agent runtime."""

    name = "newhuman.persona"

    @staticmethod
    def is_active(star_context: Any, event: Any) -> bool:
        return is_postprocess_enabled(star_context, event)

    async def process_response(
        self, agent_context: Any, llm_response: Any
    ) -> ResponseGuardOutcome:
        result = await postprocess_agent_response(agent_context, llm_response)
        if result is not None and getattr(result, "decision", None) is Decision.REFUSE:
            return ResponseGuardOutcome(blocked=True, reason="postprocess refused")
        return ResponseGuardOutcome(blocked=False)

    async def process_tool_call(self, agent_context: Any, llm_response: Any) -> bool:
        """Review direct ``send_message_to_user`` tool text before execution.

        Returns ``True`` when the tool call may proceed (possibly with rewritten
        message text), ``False`` when a review refused it.
        """
        names = list(getattr(llm_response, "tools_call_name", None) or [])
        args_list = list(getattr(llm_response, "tools_call_args", None) or [])
        for idx, name in enumerate(names):
            if name != "send_message_to_user":
                continue
            args = args_list[idx] if idx < len(args_list) else None
            if not isinstance(args, dict):
                continue
            messages = args.get("messages")
            if not isinstance(messages, list):
                continue
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                msg_type = str(msg.get("type", "")).lower()
                text = msg.get("text")
                if text is None or msg_type not in ("plain", "file"):
                    continue
                text = str(text)
                if not text.strip():
                    continue
                probe = SimpleNamespace(
                    completion_text=text,
                    result_chain=None,
                    reasoning_content=None,
                    reasoning_signature=None,
                    role="assistant",
                )
                result = await postprocess_agent_response(agent_context, probe)
                if (
                    result is not None
                    and getattr(result, "decision", None) is Decision.REFUSE
                ):
                    return False
                new_text = getattr(probe, "completion_text", "") or ""
                if not new_text.strip():
                    return False
                msg["text"] = new_text
        return True


class SimulationResponseGuard:
    """Always-on (memory mode) extraction of the simulated line before publish.

    Active whenever the current turn carries a boundary nonce (set when the
    persona was applied).  It pulls the line out of the model output, strips
    the boundary, and blocks publication when the line cannot be extracted
    (invariants I1/I7).  It runs **before** the reviewer so the gate judges the
    extracted line, never the raw wire format.
    """

    name = "newhuman.simulation"

    @staticmethod
    def is_active(star_context: Any, event: Any) -> bool:
        from astrbot.core.sim_boundary import resolve_sim_nonce

        return resolve_sim_nonce(event) is not None

    async def process_response(
        self, agent_context: Any, llm_response: Any
    ) -> ResponseGuardOutcome:
        from astrbot.core.sim_boundary import resolve_sim_nonce

        from .simulation import (
            extract_simulated_line,
            record_sim_fact,
        )

        if getattr(llm_response, "role", None) == "err":
            return ResponseGuardOutcome(blocked=False)
        raw = getattr(llm_response, "completion_text", "") or ""
        if not isinstance(raw, str):
            raw = str(raw)
        event = getattr(agent_context, "event", None)
        extraction = extract_simulated_line(raw, resolve_sim_nonce(event))
        # The audit fact keeps the outcome (ok/fail) *and* why: an unbounded
        # line succeeds with reason "unbounded", a bounded line has no reason,
        # and every fail carries one of empty/meta_leak/unterminated.
        await record_sim_fact(
            outcome="ok" if extraction.ok else "fail",
            reason=extraction.reason,
            bounded=extraction.bounded,
            raw_chars=len(raw),
            event=event,
        )
        if extraction.ok:
            llm_response.completion_text = extraction.text
            return ResponseGuardOutcome(blocked=False, reason="simulated")
        # Fail-closed: an unextractable line is never published, and the reason
        # names which failure it was.
        llm_response.completion_text = ""
        return ResponseGuardOutcome(
            blocked=True,
            reason=f"simulation:{extraction.reason or 'unusable'}",
        )

    async def process_tool_call(self, agent_context: Any, llm_response: Any) -> bool:
        """Strip the boundary from direct ``send_message_to_user`` texts."""
        from astrbot.core.sim_boundary import resolve_sim_nonce

        from .simulation import extract_simulated_line

        nonce = resolve_sim_nonce(getattr(agent_context, "event", None))
        names = list(getattr(llm_response, "tools_call_name", None) or [])
        args_list = list(getattr(llm_response, "tools_call_args", None) or [])
        for idx, name in enumerate(names):
            if name != "send_message_to_user":
                continue
            args = args_list[idx] if idx < len(args_list) else None
            if not isinstance(args, dict):
                continue
            messages = args.get("messages")
            if not isinstance(messages, list):
                continue
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                text = msg.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
                extraction = extract_simulated_line(text, nonce)
                if not extraction.ok:
                    return False
                msg["text"] = extraction.text
        return True


def register_simulation_response_guard() -> None:
    """Register the always-on simulated-line guard once."""
    global _sim_guard_instance
    if _sim_guard_instance is None:
        _sim_guard_instance = SimulationResponseGuard()
    register_response_guard(_sim_guard_instance)


def register_persona_response_guard() -> None:
    """Register the singleton persona guard once."""
    global _guard_instance
    if _guard_instance is None:
        _guard_instance = PersonaResponseGuard()
    register_response_guard(_guard_instance)
