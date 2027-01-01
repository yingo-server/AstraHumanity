"""Read-only persona data query tool.

The dynamic persona layer keeps every session on two contexts only: the main
context (used for generation) and the review context (used by the reviewer).
Nothing is injected from outside.  When the agent needs to look something up,
it calls this tool instead: the current persona's objective notes (O) or its
creation dialogue (A), optionally filtered by keyword.
"""

from __future__ import annotations

from pydantic import Field
from pydantic.dataclasses import dataclass

from astrbot import logger
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolExecResult
from astrbot.core.astr_agent_runtime.context import AstrAgentContext
from astrbot.core.persona_contract import DEFAULT_PERSONA_ID

_MAX_ITEMS = 20
_MAX_CHARS = 2000
_TOTAL_CHARS = 6000


def _clip(text: str, limit: int = _MAX_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


@dataclass
class PersonaDataQueryTool(FunctionTool[AstrAgentContext]):
    name: str = "query_persona_data"
    description: str = (
        "Read-only lookup of the active persona's stored data: its objective notes (O) "
        "or its persona dialogue (A). Use it when you need to recall what persona "
        "requirements or settings were agreed on. Optional keyword filters the results."
    )
    parameters: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["objectives", "dialogue"],
                    "description": "objectives = persona requirement notes; dialogue = persona creation dialogue.",
                },
                "keyword": {
                    "type": "string",
                    "description": "Optional keyword to filter the returned items.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of items to return (1-20).",
                    "minimum": 1,
                    "maximum": _MAX_ITEMS,
                },
            },
            "required": ["kind"],
        }
    )

    async def call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs
    ) -> ToolExecResult:
        kind = str(kwargs.get("kind", "") or "").strip().lower()
        if kind not in ("objectives", "dialogue"):
            return "error: kind must be 'objectives' or 'dialogue'."
        keyword = kwargs.get("keyword")
        keyword = keyword.strip().lower() if isinstance(keyword, str) else ""
        try:
            limit = int(kwargs.get("limit") or _MAX_ITEMS)
        except (TypeError, ValueError):
            limit = _MAX_ITEMS
        limit = max(1, min(limit, _MAX_ITEMS))

        agent_ctx = context.context
        event = getattr(agent_ctx, "event", None)
        if kind == "dialogue":
            try:
                is_private = bool(event.is_private_chat())
            except Exception:
                is_private = False
            if not is_private:
                # Persona creation dialogue (A) is operator-private content; never
                # expose it inside group chats.
                return "error: dialogue is only available in private chat."
        star_ctx = getattr(agent_ctx, "context", None)
        persona_mgr = getattr(star_ctx, "persona_manager", None)
        service = getattr(persona_mgr, "service", None)
        if persona_mgr is None or service is None:
            return "Persona data is not available."

        umo = getattr(event, "unified_msg_origin", "") or ""
        platform_name = ""
        try:
            if hasattr(event, "get_platform_name"):
                platform_name = event.get_platform_name() or ""
        except Exception:
            platform_name = ""

        persona = None
        try:
            resolve = getattr(persona_mgr, "resolve_selected_persona", None)
            if not callable(resolve):
                return "error: persona resolution is unavailable."
            persona_id, _resolved, _special = await resolve(
                umo=umo, platform_name=platform_name
            )
        except Exception:
            logger.warning(
                "query_persona_data: persona resolution failed", exc_info=True
            )
            return "error: persona lookup failed."
        if not persona_id or persona_id == "[%None]":
            return "No persona is selected for this session."
        if persona_id == "_chatui_default_":
            # WebChat's implicit default has no stored persona of its own; the
            # dynamic default persona is the one that actually shapes replies.
            persona_id = DEFAULT_PERSONA_ID
        # ``resolve_selected_persona`` only hands back a v3 snapshot
        # (name/prompt/begin_dialogs/...).  The objective notes (O) and the
        # creation dialogue (A) live in the dynamic persona context, so re-read
        # that context by the resolved id instead of inspecting the snapshot.
        get_persona = getattr(service, "get_persona", None)
        if not callable(get_persona):
            return "Persona data is not available."
        try:
            persona = await get_persona(persona_id)
        except Exception:
            logger.warning("query_persona_data: persona lookup failed", exc_info=True)
            return "error: persona lookup failed."
        if persona is None:
            return "No persona data is stored for this session."

        if kind == "objectives":
            items = [
                f"- {getattr(obj, 'text', '')}"
                for obj in (getattr(persona, "objectives", None) or [])
            ]
            empty = "This persona has no objective notes."
        else:
            items = []
            for msg in getattr(persona, "messages", None) or []:
                content = getattr(msg, "content", "") or ""
                who = "用户" if getattr(msg, "role", "") == "user" else "人格"
                items.append(f"{who}：{content}")
            empty = "This persona has no creation dialogue."

        if keyword:
            items = [item for item in items if keyword in item.lower()]
        if not items:
            return empty if not keyword else f"No matches for keyword: {keyword}"
        items = items[-limit:]
        body = "\n".join(_clip(item) for item in items)
        if len(body) > _TOTAL_CHARS:
            body = body[-_TOTAL_CHARS:]
        name = getattr(persona, "name", "") or getattr(persona, "persona_id", "") or ""
        header = f"Persona {name or persona_id} — {kind}:\n"
        return header + body


def persona_id_fallback(persona) -> str:
    return getattr(persona, "persona_id", "") or "default"


__all__ = ["PersonaDataQueryTool"]
