"""Probe: plugin handler executions write one ``plugin_handler`` fact."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.pipeline import context_utils


def _event():
    return SimpleNamespace(
        unified_msg_origin="aiocqhttp:GroupMessage:g1",
        role="member",
    )

@pytest.fixture
def fact_db(temp_db, monkeypatch):
    import astrbot.core as core

    monkeypatch.setattr(core, "db_helper", temp_db, raising=False)
    # Full sampling so the ``call_handler`` tests are deterministic; the
    # sampling tests override this per test.
    monkeypatch.setattr(
        context_utils, "PLUGIN_HANDLER_PROBE_SAMPLE_RATE", 1.0, raising=False
    )
    return temp_db

@pytest.mark.asyncio
async def test_handler_fact_records_ok(temp_db, monkeypatch):
    async def demo_handler(event):
        return None

    monkeypatch.setattr(
        context_utils,
        "star_map",
        {demo_handler.__module__: SimpleNamespace(name="demo_plugin")},
        raising=False,
    )

    await context_utils._record_handler_fact(
        handler=demo_handler,
        event=_event(),
        outcome="ok",
        error_type=None,
        elapsed=0.25,
        db_helper=temp_db,
    )

    rows = await temp_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "ok"
    assert row.reason is None
    assert row.payload == {
        "plugin": "demo_plugin",
        "handler": "demo_handler",
        "duration_ms": 250,
    }
    assert row.umo == "aiocqhttp:GroupMessage:g1"
    assert row.platform_id == "aiocqhttp"
    assert row.session_id == "g1"
    assert row.stage == "star_request"
    assert row.trust == "system"

@pytest.mark.asyncio
async def test_handler_fact_records_error_without_plugin(temp_db, monkeypatch):
    def plain_handler(event):
        return None

    monkeypatch.setattr(context_utils, "star_map", {}, raising=False)

    await context_utils._record_handler_fact(
        handler=plain_handler,
        event=_event(),
        outcome="error",
        error_type="ValueError",
        elapsed=1.5,
        db_helper=temp_db,
    )

    rows = await temp_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "error"
    assert row.reason == "ValueError"
    assert row.payload["plugin"] == ""
    assert row.payload["handler"] == "plain_handler"
    assert row.payload["duration_ms"] == 1500
    assert row.payload["duration_ms"] >= 0

@pytest.mark.asyncio
async def test_handler_fact_uses_metadata_fields(temp_db, monkeypatch):
    metadata = SimpleNamespace(
        handler_module_path="data.plugins.demo.main",
        handler_name="on_message",
    )
    monkeypatch.setattr(
        context_utils,
        "star_map",
        {"data.plugins.demo.main": SimpleNamespace(name="demo")},
        raising=False,
    )

    await context_utils._record_handler_fact(
        handler=metadata,
        event=_event(),
        outcome="ok",
        error_type=None,
        elapsed=0.0,
        db_helper=temp_db,
    )

    rows = await temp_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].payload == {
        "plugin": "demo",
        "handler": "on_message",
        "duration_ms": 0,
    }

@pytest.mark.asyncio
async def test_handler_fact_never_raises_on_broken_handler(temp_db, monkeypatch):
    class BrokenHandler:
        @property
        def handler_module_path(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(context_utils, "star_map", {}, raising=False)

    # Attribute access on the handler explodes while resolving its identity.
    await context_utils._record_handler_fact(
        handler=BrokenHandler(),
        event=_event(),
        outcome="ok",
        error_type=None,
        elapsed=0.01,
        db_helper=temp_db,
    )
    assert await temp_db.list_fact_events(kind="plugin_handler") == []

@pytest.mark.asyncio
async def test_handler_fact_never_raises_when_identity_lookup_fails(
    temp_db, monkeypatch
):
    def boom(handler):
        raise RuntimeError("no identity")

    monkeypatch.setattr(context_utils, "_handler_identity", boom)

    await context_utils._record_handler_fact(
        handler=lambda event: None,
        event=_event(),
        outcome="error",
        error_type="RuntimeError",
        elapsed=0.01,
        db_helper=temp_db,
    )
    assert await temp_db.list_fact_events(kind="plugin_handler") == []

@pytest.mark.asyncio
async def test_call_handler_records_ok_fact_and_keeps_yield(fact_db):
    async def ok_handler(event):
        return "done"

    yielded = [ret async for ret in context_utils.call_handler(_event(), ok_handler)]
    assert yielded == ["done"]

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "ok"
    assert row.reason is None
    assert row.payload["handler"] == "ok_handler"
    assert row.payload["duration_ms"] >= 0

@pytest.mark.asyncio
async def test_call_handler_records_error_fact_and_reraises(fact_db):
    async def failing_handler(event):
        raise ValueError("nope")

    with pytest.raises(ValueError):
        async for _ in context_utils.call_handler(_event(), failing_handler):
            pass

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "error"
    assert row.reason == "ValueError"
    assert row.payload["handler"] == "failing_handler"
    assert row.payload["duration_ms"] >= 0

@pytest.mark.asyncio
async def test_call_handler_records_error_for_async_generator_failure(fact_db):
    async def yielding_handler(event):
        yield "first"
        raise RuntimeError("mid-stream")

    collected = []
    with pytest.raises(RuntimeError):
        async for ret in context_utils.call_handler(_event(), yielding_handler):
            collected.append(ret)
    assert collected == ["first"]

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].action == "error"
    assert rows[0].reason == "RuntimeError"
    assert rows[0].payload["handler"] == "yielding_handler"


@pytest.mark.asyncio
async def test_call_handler_early_close_records_no_fact(fact_db):
    """Consumer closing the generator early is not a handler failure."""
    import contextlib

    async def yielding_handler(event):
        yield "first"
        yield "second"

    collected = []
    async with contextlib.aclosing(
        context_utils.call_handler(_event(), yielding_handler)
    ) as stream:
        async for ret in stream:
            collected.append(ret)
            break

    assert collected == ["first"]
    assert await fact_db.list_fact_events(kind="plugin_handler") == []


@pytest.mark.asyncio
async def test_call_handler_type_error_is_recorded_as_error(fact_db):
    """Argument mismatch means the handler never ran: record it as an error."""

    async def takes_two(event, extra):
        return "nope"

    yielded = [ret async for ret in context_utils.call_handler(_event(), takes_two)]
    assert yielded == []

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].action == "error"
    assert rows[0].reason == "TypeError"


# --- wrapper unwrapping ---------------------------------------------------


@pytest.mark.asyncio
async def test_handler_identity_unwraps_partial(temp_db, monkeypatch):
    """A functools.partial handler reports the wrapped function's identity."""
    import functools

    async def real_handler(event, extra=None):
        return None

    monkeypatch.setattr(
        context_utils,
        "star_map",
        {real_handler.__module__: SimpleNamespace(name="demo_plugin")},
        raising=False,
    )

    partial_handler = functools.partial(real_handler, extra=1)
    # The wrapper itself has no __module__ / __name__ of its own.
    assert context_utils._handler_identity(partial_handler) == (
        "demo_plugin",
        "real_handler",
    )

    await context_utils._record_handler_fact(
        handler=partial_handler,
        event=_event(),
        outcome="ok",
        error_type=None,
        elapsed=0.5,
        db_helper=temp_db,
    )

    rows = await temp_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].payload == {
        "plugin": "demo_plugin",
        "handler": "real_handler",
        "duration_ms": 500,
    }


@pytest.mark.asyncio
async def test_handler_identity_unwraps_decorated_wrapper(temp_db, monkeypatch):
    """A decorator wrapper exposing __wrapped__ is peeled off."""
    import functools

    async def target_handler(event):
        return None

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(event):
            return await func(event)

        return wrapper

    decorated = decorator(target_handler)
    # wraps() copies __name__/__module__ onto the wrapper, so give it a
    # distinctive module to prove the unwrap (not the wrapper) is used.
    decorated.__module__ = "some.decorator.module"
    decorated.__name__ = "wrapper"

    monkeypatch.setattr(
        context_utils,
        "star_map",
        {target_handler.__module__: SimpleNamespace(name="demo_plugin")},
        raising=False,
    )

    assert context_utils._handler_identity(decorated) == (
        "demo_plugin",
        "target_handler",
    )

    await context_utils._record_handler_fact(
        handler=decorated,
        event=_event(),
        outcome="ok",
        error_type=None,
        elapsed=0.01,
        db_helper=temp_db,
    )
    rows = await temp_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].payload["plugin"] == "demo_plugin"
    assert rows[0].payload["handler"] == "target_handler"


@pytest.mark.asyncio
async def test_handler_identity_unwraps_partial_over_decorated():
    """Unwrapping walks through nested wrappers and falls back safely."""
    import functools

    async def inner(event):
        return None

    @functools.wraps(inner)
    async def wrapper(event):
        return await inner(event)

    wrapper.__name__ = "wrapper"

    nested = functools.partial(wrapper)
    _, name = context_utils._handler_identity(nested)
    assert name == "inner"


def test_handler_identity_falls_back_to_type_name(monkeypatch):
    """Non-function callables degrade to the class name."""
    monkeypatch.setattr(context_utils, "star_map", {}, raising=False)

    class Callable_:
        def __call__(self, event):  # pragma: no cover - never invoked
            return None

    plugin, name = context_utils._handler_identity(Callable_())
    assert plugin == ""
    assert name == "Callable_"


# --- sampling -------------------------------------------------------------


@pytest.mark.asyncio
async def test_call_handler_sampling_zero_skips_ok_but_keeps_error(
    fact_db, monkeypatch
):
    """With sampling disabled, ok calls write nothing but errors still land."""
    monkeypatch.setattr(
        context_utils, "PLUGIN_HANDLER_PROBE_SAMPLE_RATE", 0.0, raising=False
    )

    async def ok_handler(event):
        return "done"

    async def failing_handler(event):
        raise ValueError("nope")

    yielded = [ret async for ret in context_utils.call_handler(_event(), ok_handler)]
    assert yielded == ["done"]
    assert await fact_db.list_fact_events(kind="plugin_handler") == []

    with pytest.raises(ValueError):
        async for _ in context_utils.call_handler(_event(), failing_handler):
            pass

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "error"
    assert row.reason == "ValueError"
    assert row.payload["handler"] == "failing_handler"


@pytest.mark.asyncio
async def test_call_handler_sampling_rate_one_records_ok(fact_db, monkeypatch):
    monkeypatch.setattr(
        context_utils, "PLUGIN_HANDLER_PROBE_SAMPLE_RATE", 1.0, raising=False
    )

    async def ok_handler(event):
        return None

    [ret async for ret in context_utils.call_handler(_event(), ok_handler)]

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].action == "ok"
    assert rows[0].payload["handler"] == "ok_handler"


def test_should_record_handler_fact_semantics(monkeypatch):
    monkeypatch.setattr(
        context_utils, "PLUGIN_HANDLER_PROBE_SAMPLE_RATE", 0.0, raising=False
    )
    assert context_utils._should_record_handler_fact("ok") is False
    assert context_utils._should_record_handler_fact("error") is True

    monkeypatch.setattr(
        context_utils, "PLUGIN_HANDLER_PROBE_SAMPLE_RATE", 1.0, raising=False
    )
    assert context_utils._should_record_handler_fact("ok") is True
    assert context_utils._should_record_handler_fact("error") is True


@pytest.mark.asyncio
async def test_call_handler_partial_records_wrapped_handler_name(fact_db):
    """End to end: partial-wrapped handler records the wrapped name."""
    import functools

    async def real_handler(event, extra=None):
        return "value"

    partial_handler = functools.partial(real_handler, extra=42)
    yielded = [
        ret async for ret in context_utils.call_handler(_event(), partial_handler)
    ]
    assert yielded == ["value"]

    rows = await fact_db.list_fact_events(kind="plugin_handler")
    assert len(rows) == 1
    assert rows[0].payload["handler"] == "real_handler"
