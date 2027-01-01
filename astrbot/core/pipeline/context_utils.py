import functools
import inspect
import random
import sys
import time
import traceback
import typing as T

from astrbot import logger
from astrbot.core.message.interactive_ui import ViewResult, emit_view
from astrbot.core.message.message_event_result import CommandResult, MessageEventResult
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.star.star import star_map
from astrbot.core.star.star_handler import EventType, star_handlers_registry
from astrbot.core.utils.plugin_scope import plugin_id_for_callback, plugin_scope


def _unwrap_handler(handler: T.Any) -> T.Any:
    """Peel wrapper layers off a handler callable, best effort.

    Handles ``functools.partial`` (``.func``), decorator wrappers exposing
    ``__wrapped__`` and objects carrying a ``.func`` attribute.  The walk is
    cycle-safe: revisiting an object stops the unwrapping.  Never raises (any
    attribute error just ends the walk) and returns the original object when
    nothing can be unwrapped.
    """
    seen: set[int] = set()
    target = handler
    while id(target) not in seen:
        seen.add(id(target))
        nxt = None
        if isinstance(target, functools.partial):
            nxt = target.func
        else:
            wrapped = getattr(target, "__wrapped__", None)
            if wrapped is not None and wrapped is not target:
                nxt = wrapped
            else:
                func = getattr(target, "func", None)
                if callable(func) and func is not target:
                    nxt = func
        if nxt is None or nxt is target:
            break
        target = nxt
    return target


def _handler_identity(handler: T.Any) -> tuple[str, str]:
    """Best-effort ``(plugin_name, handler_name)`` for a plugin handler callable.

    ``StarHandlerMetadata``-like objects answer directly through
    ``handler_module_path`` / ``handler_name``.  For plain callables -- which
    may be ``functools.partial`` objects or decorator wrappers -- wrapper layers
    are peeled off first (:func:`_unwrap_handler`) so the *wrapped* function
    supplies ``__module__`` / ``__name__``; otherwise the wrapper's own name
    would be reported.  Unresolvable handlers degrade to an empty plugin name
    and ``type(handler).__name__``.
    """
    module_path = getattr(handler, "handler_module_path", None)
    handler_name = getattr(handler, "handler_name", None)

    if not module_path or not handler_name:
        target = _unwrap_handler(handler)
        if not module_path:
            module_path = getattr(target, "__module__", None) or getattr(
                handler, "__module__", None
            )
        if not handler_name:
            handler_name = getattr(target, "__name__", None) or getattr(
                handler, "__name__", None
            )

    plugin_name = ""
    if module_path:
        metadata = star_map.get(str(module_path))
        name = getattr(metadata, "name", None)
        if name:
            plugin_name = str(name)
    if not handler_name:
        handler_name = type(handler).__name__
    return plugin_name, str(handler_name)


# Share of *successful* plugin handler calls that write a ``plugin_handler``
# fact.  Failures are always recorded; successes are sampled because the write
# (an INSERT plus commit) sits in the handler hot path -- one DB write per
# handler call is what this probe was flagged for.  0.2 keeps a representative
# 1-in-5 sample of the ok trajectory (enough to see which handlers run and
# their latency distribution) while cutting success writes by 5x.  Set to 1.0
# for full recording, or 0.0 to record failures only.  Tunable at runtime /
# from tests because it is read on every call.
PLUGIN_HANDLER_PROBE_SAMPLE_RATE = 0.2


def _should_record_handler_fact(outcome: str) -> bool:
    """Whether a fact should be written for a call with ``outcome``."""
    if outcome != "ok":
        return True
    rate = PLUGIN_HANDLER_PROBE_SAMPLE_RATE
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        return True
    if rate >= 1.0:
        return True
    if rate <= 0.0:
        return False
    return random.random() < rate


async def _record_handler_fact(
    *,
    handler: T.Any,
    event: AstrMessageEvent,
    outcome: str,
    error_type: str | None,
    elapsed: float,
    db_helper=None,
) -> None:
    """Append one ``plugin_handler`` fact (best effort, never raises).

    Awaited inline from :func:`call_handler`: the handler loop owns its task
    lifetime, and leaving a detached task behind breaks callers that assert a
    clean event loop.  Sampling (see ``PLUGIN_HANDLER_PROBE_SAMPLE_RATE``) is
    decided by the caller, so this writer always writes.
    """
    try:
        if db_helper is None:
            core_mod = sys.modules.get("astrbot.core")
            db_helper = getattr(core_mod, "db_helper", None)
        if db_helper is None:
            return
        from astrbot.core.fact_ledger import (
            FACT_PLUGIN_HANDLER,
            TRUST_SYSTEM,
            build_fact,
            record_fact,
        )

        plugin_name, handler_name = _handler_identity(handler)
        fields = build_fact(
            kind=FACT_PLUGIN_HANDLER,
            event=event,
            action=outcome,
            reason=error_type,
            stage="star_request",
            trust=TRUST_SYSTEM,
            payload={
                "plugin": plugin_name,
                "handler": handler_name,
                "duration_ms": int(max(0.0, elapsed) * 1000),
            },
        )
        await record_fact(db_helper, **fields)
    except BaseException:
        # Includes CancelledError during teardown: the probe must never break
        # the caller's cancellation/close path.
        logger.debug("plugin handler fact failed", exc_info=True)


async def call_handler(
    event: AstrMessageEvent,
    handler: T.Callable[..., T.Awaitable[T.Any] | T.AsyncGenerator[T.Any, None]],
    *args,
    **kwargs,
) -> T.AsyncGenerator[T.Any, None]:
    """执行事件处理函数并处理其返回结果

    该方法负责调用处理函数并处理不同类型的返回值。它支持两种类型的处理函数:
    1. 异步生成器: 实现洋葱模型，每次 yield 都会将控制权交回上层
    2. 协程: 执行一次并处理返回值

    Args:
        event (AstrMessageEvent): 事件对象
        handler (Awaitable): 事件处理函数

    Returns:
        AsyncGenerator[None, None]: 异步生成器，用于在管道中传递控制流

    """
    started = time.monotonic()
    outcome = "ok"
    error_type: str | None = None
    should_record = True
    try:
        ready_to_call = None  # 一个协程或者异步生成器

        trace_ = None

        try:
            ready_to_call = handler(event, *args, **kwargs)
        except TypeError:
            outcome = "error"
            error_type = "TypeError"
            logger.error(
                "Plugin Handler arguments do not match its definition.",
                exc_info=True,
            )

        if not ready_to_call:
            return

        if inspect.isasyncgen(ready_to_call):
            _has_yielded = False
            try:
                async for ret in ready_to_call:
                    # 这里逐步执行异步生成器, 对于每个 yield 返回的 ret, 执行下面的代码
                    # 返回值只能是 MessageEventResult 或者 None（无返回值）
                    _has_yielded = True
                    if isinstance(ret, ViewResult) and ret.name is not None:
                        await emit_view(
                            event, getattr(handler, "func", handler).__module__, ret
                        )
                        if not event.platform_meta.support_ui_interaction:
                            event.set_result(event.plain_result(ret.text))
                        yield
                        continue
                    if isinstance(ret, MessageEventResult | CommandResult):
                        # 如果返回值是 MessageEventResult, 设置结果并继续
                        event.set_result(ret)
                        yield
                    else:
                        # 如果返回值是 None, 则不设置结果并继续
                        # 继续执行后续阶段
                        yield ret
                if not _has_yielded:
                    # 如果这个异步生成器没有执行到 yield 分支
                    yield
            except Exception as e:
                logger.error(f"Previous Error: {trace_}")
                raise e
        elif inspect.iscoroutine(ready_to_call):
            # 如果只是一个协程, 直接执行
            ret = await ready_to_call
            if isinstance(ret, ViewResult) and ret.name is not None:
                await emit_view(
                    event, getattr(handler, "func", handler).__module__, ret
                )
                if not event.platform_meta.support_ui_interaction:
                    event.set_result(event.plain_result(ret.text))
                yield
                return
            if isinstance(ret, MessageEventResult | CommandResult):
                event.set_result(ret)
                yield
            else:
                yield ret

    except GeneratorExit:
        # The consumer closed the generator early (aclosing / break): the
        # handler did not fail, so no fact is written for that path.
        should_record = False
        raise
    except BaseException as exc:
        # Exception or cancellation: the handler call did not complete.
        outcome = "error"
        error_type = type(exc).__name__
        raise
    finally:
        # Awaited inline (see _record_handler_fact); never raises.  Failures
        # are always recorded, successes are sampled (see
        # PLUGIN_HANDLER_PROBE_SAMPLE_RATE) to keep the hot path cheap.
        if should_record and _should_record_handler_fact(outcome):
            await _record_handler_fact(
                handler=handler,
                event=event,
                outcome=outcome,
                error_type=error_type,
                elapsed=time.monotonic() - started,
            )


async def call_event_hook(
    event: AstrMessageEvent,
    hook_type: EventType,
    *args,
    context_observer: T.Callable[[str], None] | None = None,
    **kwargs,
) -> bool:
    """Invoke plugin hooks and record changes to this execution's working context.

    Args:
        event: Message used to select eligible plugin handlers.
        hook_type: Hook to dispatch.
        *args: Positional arguments passed to plugin handlers.
        context_observer: Host callback observing working history before and after hooks.
        **kwargs: Keyword arguments passed to plugin handlers.

    Returns:
        Whether a plugin stopped event propagation.
    """
    handlers = star_handlers_registry.get_handlers_by_event_type(
        hook_type,
        plugins_name=event.plugins_name,
    )
    if handlers and context_observer is not None:
        context_observer("unknown")
    try:
        for handler in handlers:
            plugin = star_map.get(handler.handler_module_path)
            plugin_name = plugin.name if plugin else handler.handler_module_path
            plugin_display_name = plugin.display_name if plugin else None
            handler_category = (
                "llm_tool" if hook_type == EventType.OnCallingFuncToolEvent else "hook"
            )
            event.trace.record(
                "handler_start",
                kind="plugin_handler",
                status="running",
                plugin=plugin_name,
                plugin_display_name=plugin_display_name or plugin_name,
                handler=handler.handler_name,
                handler_full_name=handler.handler_full_name,
                handler_type=handler.event_type.name,
                handler_category=handler_category,
                hook=hook_type.name,
            )
            try:
                logger.debug(
                    f"hook({hook_type.name}) -> {plugin_name} - {handler.handler_name}",
                )
                plugin_id = (
                    plugin.plugin_id
                    if plugin
                    else plugin_id_for_callback(
                        handler.handler, handler.handler_module_path
                    )
                )
                with plugin_scope(plugin_id):
                    outcome = handler.handler(event, *args, **kwargs)
                    if inspect.isawaitable(outcome):
                        await outcome
            except BaseException as exc:
                logger.error(traceback.format_exc(), extra={"plugin_name": plugin_name})
                event.trace.record(
                    "handler_end",
                    kind="plugin_handler",
                    status="error",
                    plugin=plugin_name,
                    plugin_display_name=plugin_display_name or plugin_name,
                    handler=handler.handler_name,
                    handler_full_name=handler.handler_full_name,
                    handler_type=handler.event_type.name,
                    handler_category=handler_category,
                    hook=hook_type.name,
                )
                if not isinstance(exc, Exception):
                    raise
            else:
                event.trace.record(
                    "handler_end",
                    kind="plugin_handler",
                    status="success",
                    plugin=plugin_name,
                    plugin_display_name=plugin_display_name or plugin_name,
                    handler=handler.handler_name,
                    handler_full_name=handler.handler_full_name,
                    handler_type=handler.event_type.name,
                    handler_category=handler_category,
                    hook=hook_type.name,
                )

            if event.is_stopped() and hook_type != EventType.OnAgentDoneEvent:
                logger.info(
                    f"{plugin_name} - {handler.handler_name} stopped event propagation.",
                )
                return True

        return event.is_stopped()

    finally:
        if handlers and context_observer is not None:
            context_observer("plugin")
