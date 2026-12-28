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


def register_persona_response_guard() -> None:
    """Register the singleton persona guard once."""
    global _guard_instance
    if _guard_instance is None:
        _guard_instance = PersonaResponseGuard()
    register_response_guard(_guard_instance)
