import logging

from typing import TYPE_CHECKING, Any

logger = logging.getLogger(__name__)

from mcp.types import CallToolResult

from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool
from astrbot.core.astr_agent_runtime.context import AstrAgentContext
from astrbot.core.astr_agent_runtime.history import ConversationHistoryObserver
from astrbot.core.pipeline.context_utils import call_event_hook
from astrbot.core.star.star_handler import EventType

if TYPE_CHECKING:
    from astrbot.core.provider.entities import ProviderRequest


class MainAgentHooks(BaseAgentRunHooks[AstrAgentContext]):
    """Lifecycle hooks for main-agent runs (plugin hooks are skipped for delegated subagents)."""

    def __init__(
        self,
        request: "ProviderRequest | None" = None,
        *,
        context_observer: ConversationHistoryObserver | None = None,
    ) -> None:
        """Bind hooks to the prepared native request when one is available.

        Args:
            request: Native request with conversation and tool settings.
            context_observer: Host observer for plugin context mutations.
        """
        self._request = request
        self._context_observer = context_observer

    @staticmethod
    def _is_subagent(run_context: ContextWrapper[AstrAgentContext]) -> bool:
        return bool(getattr(run_context.context, "is_subagent", False))

    async def on_agent_begin(
        self, run_context: ContextWrapper[AstrAgentContext]
    ) -> None:
        if self._is_subagent(run_context):
            return
        if self._request is not None:
            from astrbot.core.astr_agent_runtime.main_agent import subagent

            conversation = self._request.conversation
            await subagent.begin_main_agent(
                run_context,
                conversation_id=conversation.cid if conversation is not None else None,
                tools=self._request.func_tool,
            )
        await call_event_hook(
            run_context.context.event,
            EventType.OnAgentBeginEvent,
            run_context,
            context_observer=self._context_observer,
        )

    async def on_llm_response(self, run_context, llm_response) -> None:
        if not self._is_subagent(run_context):
            if llm_response.reasoning_content:
                # we will use this in result_decorate stage to inject reasoning content to chain
                run_context.context.event.set_extra(
                    "_llm_reasoning_content", llm_response.reasoning_content
                )

            await call_event_hook(
                run_context.context.event,
                EventType.OnLLMResponseEvent,
                llm_response,
                context_observer=self._context_observer,
            )

        # AstraHumanity: post-process the reply for the dynamic persona layer
        # (decision: pass / rewrite / refuse).  Delegated sub-agents that carry
        # a persona must also pass through the reviewer, and any failure is
        # fail-closed (clear the reply rather than leaking it unreviewed).
        try:
            from astrbot.core.newhuman.postprocess_hook import (
                postprocess_agent_response,
            )

            await postprocess_agent_response(run_context.context, llm_response)
        except Exception as e:
            logger.error(f"newhuman postprocess hook error: {e}", exc_info=True)
            try:
                from astrbot.core.newhuman.postprocess_hook import (
                    _clear_reasoning_extra,
                    _clear_text,
                )

                _clear_text(llm_response)
                _clear_reasoning_extra(run_context.context.event)
            except Exception:
                if hasattr(llm_response, "completion_text"):
                    llm_response.completion_text = ""

    async def on_agent_done(self, run_context, llm_response) -> None:
        if self._is_subagent(run_context):
            return
        await call_event_hook(
            run_context.context.event,
            EventType.OnAgentDoneEvent,
            run_context,
            llm_response,
            context_observer=self._context_observer,
        )

    async def on_tool_start(
        self,
        run_context: ContextWrapper[AstrAgentContext],
        tool: FunctionTool[Any],
        tool_args: dict | None,
    ) -> None:
        if self._is_subagent(run_context):
            return
        await call_event_hook(
            run_context.context.event,
            EventType.OnUsingLLMToolEvent,
            tool,
            tool_args,
            context_observer=self._context_observer,
        )

    async def on_tool_end(
        self,
        run_context: ContextWrapper[AstrAgentContext],
        tool: FunctionTool[Any],
        tool_args: dict | None,
        tool_result: CallToolResult | None,
    ) -> None:
        run_context.context.event.clear_result()
        if self._is_subagent(run_context):
            return
        await call_event_hook(
            run_context.context.event,
            EventType.OnLLMToolRespondEvent,
            tool,
            tool_args,
            tool_result,
            context_observer=self._context_observer,
        )


class EmptyAgentHooks(BaseAgentRunHooks[AstrAgentContext]):
    pass
