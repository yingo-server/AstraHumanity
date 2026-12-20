from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any, cast


async def resolve_maybe_awaitable[T](value: T | Awaitable[T]) -> T:
    # Await the coroutine once; a result that is still awaitable is a value the
    # caller returned, not something we should loop on forever.
    if inspect.isawaitable(value):
        value = await cast(Awaitable[T], value)
    return cast(T, value)


async def run_maybe_async[T](
    operation: Callable[[], T | Awaitable[T]] | T | Awaitable[T],
) -> T:
    result: Any = operation() if callable(operation) else operation
    return await resolve_maybe_awaitable(result)
