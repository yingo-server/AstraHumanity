from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import cast

from astrbot.core import logger
from astrbot.core.config.runtime import MessageConfig, current_message_config
from astrbot.core.log import log_context
from astrbot.core.message.components import UIInteraction
from astrbot.core.platform import AstrMessageEvent
from astrbot.core.platform.astr_message_event import event_context
from astrbot.core.platform.sources.webchat.webchat_event import WebChatMessageEvent
from astrbot.core.platform.sources.wecom_ai_bot.wecomai_event import (
    WecomAIBotMessageEvent,
)
from astrbot.core.utils.trace import trace_execution

from .bootstrap import ensure_builtin_stages_registered
from .context import PipelineContext
from .stage import Stage, registered_stages
from .stage_order import STAGES_ORDER


class PipelineScheduler:
    """管道调度器，负责调度各个阶段的执行"""

    def __init__(self, context: PipelineContext) -> None:
        ensure_builtin_stages_registered()
        self._stage_classes = sorted(
            registered_stages,
            key=lambda x: (
                STAGES_ORDER.index(x.__name__)
                if x.__name__ in STAGES_ORDER
                else len(STAGES_ORDER)
            ),
        )
        self.ctx = context  # 上下文对象
        self.stages: list[Stage] = []  # 存储阶段实例
        # Strong references to in-flight fact-ledger writes (asyncio only keeps
        # weak references to tasks).
        self._fact_tasks: set = set()

    async def initialize(self) -> None:
        """初始化管道调度器时, 初始化所有阶段"""
        for stage_cls in self._stage_classes:
            stage_instance = stage_cls()  # 创建实例
            await stage_instance.initialize(self.ctx)
            self.stages.append(stage_instance)

    async def _process_stages(self, event: AstrMessageEvent, from_stage=0) -> None:
        """依次执行各个阶段

        Args:
            event (AstrMessageEvent): 事件对象
            from_stage (int): 从第几个阶段开始执行, 默认从0开始

        """
        for i in range(from_stage, len(self.stages)):
            stage = self.stages[i]  # 获取当前要执行的阶段
            # logger.debug(f"执行阶段 {stage.__class__.__name__}")
            coroutine = stage.process(
                event,
            )  # 调用阶段的process方法, 返回协程或者异步生成器

            if isinstance(coroutine, AsyncGenerator):
                # 如果返回的是异步生成器, 实现洋葱模型的核心
                agen = cast(AsyncGenerator[None], coroutine)
                # Close suspended stages here so their execution cleanup completes.
                async with aclosing(agen):
                    async for _ in agen:
                        # 此处是前置处理完成后的暂停点(yield), 下面开始执行后续阶段
                        if event.is_stopped():
                            logger.debug(
                                f"Stage {stage.__class__.__name__} stopped event propagation.",
                            )
                            break

                        # 递归调用, 处理所有后续阶段
                        await self._process_stages(event, i + 1)

                        # 此处是后续所有阶段处理完毕后返回的点, 执行后置处理
                        if event.is_stopped():
                            logger.debug(
                                f"Stage {stage.__class__.__name__} stopped event propagation.",
                            )
                            # The downstream stages already handled this result.
                            return
            else:
                # 如果返回的是普通协程(不含yield的async函数), 则不进入下一层(基线条件)
                # 简单地等待它执行完成, 然后继续执行下一个阶段
                await coroutine

                if event.is_stopped():
                    logger.debug(
                        f"Stage {stage.__class__.__name__} stopped event propagation."
                    )
                    break

    def _spawn_fact(self, coro) -> None:
        """Schedule a fact-ledger write without blocking the pipeline."""
        import asyncio

        task = asyncio.create_task(coro)
        self._fact_tasks.add(task)
        task.add_done_callback(self._fact_tasks.discard)

    def _record_gateway_ingress(self, event: AstrMessageEvent) -> None:
        """Write one gateway_inbound fact for every event that enters the pipeline."""
        db_helper = getattr(self.ctx, "db_helper", None)
        if db_helper is None:
            return
        try:
            from astrbot.core.fact_ledger import (
                FACT_GATEWAY_INBOUND,
                record_event_fact,
            )

            message_obj = getattr(event, "message_obj", None)
            payload = {
                "message_id": str(getattr(message_obj, "message_id", "") or ""),
                "self_id": str(getattr(message_obj, "self_id", "") or ""),
                "sender_id": str(getattr(event, "get_sender_id", lambda: "")() or ""),
                "wake": bool(getattr(event, "is_at_or_wake_command", False)),
                "text_len": len(getattr(event, "message_str", "") or ""),
            }
            self._spawn_fact(
                record_event_fact(
                    db_helper,
                    kind=FACT_GATEWAY_INBOUND,
                    event=event,
                    stage="pipeline_ingress",
                    action="accept",
                    payload=payload,
                )
            )
        except Exception:
            logger.debug("gateway ingress fact failed", exc_info=True)

    def _record_gateway_egress(self, event: AstrMessageEvent) -> None:
        """Write one gateway_outbound fact when the turn actually sent something."""
        db_helper = getattr(self.ctx, "db_helper", None)
        if db_helper is None:
            return
        try:
            from astrbot.core.fact_ledger import (
                FACT_GATEWAY_OUTBOUND,
                record_event_fact,
            )

            sent = bool(getattr(event, "_has_send_oper", False))
            if not sent:
                return
            result = event.get_result()
            chain = getattr(result, "chain", None) or []
            payload = {
                "components": len(chain),
                "component_types": [
                    str(
                        getattr(getattr(c, "type", ""), "value", getattr(c, "type", ""))
                    )
                    for c in chain
                ],
            }
            self._spawn_fact(
                record_event_fact(
                    db_helper,
                    kind=FACT_GATEWAY_OUTBOUND,
                    event=event,
                    stage="pipeline_egress",
                    action="sent",
                    payload=payload,
                )
            )
        except Exception:
            logger.debug("gateway egress fact failed", exc_info=True)

    async def execute(self, event: AstrMessageEvent) -> None:
        """执行 pipeline

        Args:
            event (AstrMessageEvent): 事件对象

        """
        snapshot, override_paths = (
            self.ctx.plugin_manager.context.astrbot_config_mgr._create_message_config(
                event.unified_msg_origin
            )
        )
        scope = MessageConfig(
            event.unified_msg_origin, snapshot, self.ctx, override_paths
        )
        token = current_message_config.set(scope)
        try:
            with (
                log_context(event.get_platform_id(), event.get_platform_name()),
                event_context(event),
                trace_execution(event.trace),
            ):
                self._record_gateway_ingress(event)
                try:
                    await self._process_stages(event)
                finally:
                    try:
                        interaction = event.get_ui_interaction()
                        if isinstance(interaction, UIInteraction):
                            import asyncio

                            from astrbot.core.message.components import Json
                            from astrbot.core.message.interactive_ui import view_store
                            from astrbot.core.message.message_event_result import (
                                MessageChain,
                            )

                            receipt = await asyncio.to_thread(
                                view_store.finish,
                                interaction.view.id,
                                interaction.interaction_id,
                                error={
                                    "code": "ACTION_FAILED",
                                    "message": "The action was not completed.",
                                },
                            )
                            if not event.get_extra("ui_action_acknowledged"):
                                await event.send(
                                    MessageChain(
                                        chain=[Json(receipt)],
                                        type="ui_action_result",
                                    )
                                )
                    finally:
                        # Send the closing frame even when a stage raised, so
                        # WebChat SSE consumers never wait forever.
                        if isinstance(
                            event, WebChatMessageEvent | WecomAIBotMessageEvent
                        ):
                            try:
                                await event.send(None)
                            except Exception:
                                logger.warning(
                                    "failed to send closing frame", exc_info=True
                                )

                logger.debug("pipeline execution completed.")
        finally:
            self._record_gateway_egress(event)
            # Child tasks may outlive this scope; do not let them reuse stale values.
            scope.active = False
            current_message_config.reset(token)
