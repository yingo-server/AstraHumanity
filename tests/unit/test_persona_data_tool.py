"""Tests for the read-only ``query_persona_data`` tool.

Regression guard for defect #22: ``resolve_selected_persona`` returns a *v3
snapshot dict* (``name`` / ``prompt`` / ``begin_dialogs`` / ...) that carries
neither the objective notes (O) nor the creation dialogue (A).  The tool must
therefore re-read the dynamic persona context through
``persona_manager.service.get_persona(persona_id)`` after resolving the id —
otherwise it always answers "no objective notes" / "no creation dialogue" and
degrades the header to "Persona default".

The fakes below duck-type the newhuman persona manager (the tool only touches
``resolve_selected_persona`` and ``service.get_persona``) while the store and
the service are the real in-memory implementations, so every assertion runs
through the real ``PersonaDataQueryTool.call`` body.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

import astrbot.api  # noqa: F401  # import first to avoid a circular import
from astrbot.core.astr_agent_runtime.tools.persona_data_tools import (
    PersonaDataQueryTool,
)
from astrbot.core.newhuman.models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    PersonaContext,
    PersonaMessage,
    PersonaObjective,
)
from astrbot.core.newhuman.service import PersonaContextService
from astrbot.core.newhuman.store import InMemoryPersonaStore
from astrbot.core.persona_contract import DEFAULT_PERSONA_ID

NO_PERSONA = "No persona is selected for this session."
NO_STORED = "No persona data is stored for this session."
NO_OBJECTIVES = "This persona has no objective notes."
NO_DIALOGUE = "This persona has no creation dialogue."


class _FakeEvent:
    """Minimal event surface used by the tool."""

    def __init__(
        self,
        *,
        is_private: bool = True,
        platform: str = "webchat",
        umo: str = "webchat:FriendMessage:session-1",
    ) -> None:
        self.unified_msg_origin = umo
        self._is_private = is_private
        self._platform = platform

    def is_private_chat(self) -> bool:
        return self._is_private

    def get_platform_name(self) -> str:
        return self._platform


class _RecordingService(PersonaContextService):
    """Real service that records which personas were looked up."""

    def __init__(self, store: InMemoryPersonaStore) -> None:
        super().__init__(store)
        self.queried: list[str] = []

    async def get_persona(self, persona_id: str) -> PersonaContext | None:
        self.queried.append(persona_id)
        return await super().get_persona(persona_id)


class _CountingStore(InMemoryPersonaStore):
    """Real store that counts writes so read-only behaviour is observable."""

    def __init__(self) -> None:
        super().__init__()
        self.writes = 0

    async def save(self, persona: PersonaContext) -> None:
        self.writes += 1
        await super().save(persona)

    async def delete(self, persona_id: str) -> None:
        self.writes += 1
        await super().delete(persona_id)


class _FakePersonaManager:
    """Duck-types the newhuman persona manager for the tool's two calls."""

    def __init__(
        self,
        service: PersonaContextService,
        selected_id: str | None,
        *,
        snapshot: dict | None = None,
        webchat_special_default: bool = False,
    ) -> None:
        self.service = service
        self._selected_id = selected_id
        self._snapshot = snapshot
        self._webchat_special_default = webchat_special_default
        self.resolve_calls: list[tuple[str, str]] = []

    async def resolve_selected_persona(self, *, umo, platform_name):
        self.resolve_calls.append((str(umo), platform_name))
        return self._selected_id, self._snapshot, self._webchat_special_default


def make_persona(
    persona_id: str,
    name: str,
    *,
    objectives: tuple[str, ...] = (),
    messages: tuple[tuple[str, str], ...] = (),
) -> PersonaContext:
    return PersonaContext(
        persona_id=persona_id,
        name=name,
        objectives=[
            PersonaObjective(text=text, round_index=index, seq=index)
            for index, text in enumerate(objectives, start=1)
        ],
        messages=[
            PersonaMessage(role=role, content=content, seq=index)
            for index, (role, content) in enumerate(messages, start=1)
        ],
    )


def v3_snapshot(persona_id: str) -> dict:
    """The v3 persona snapshot the resolver really returns (no O, no A)."""
    return {
        "name": persona_id,
        "prompt": "RAW_SYSTEM_PROMPT_SHOULD_NOT_LEAK",
        "begin_dialogs": [],
        "tools": None,
        "skills": None,
    }


def make_context(
    manager: _FakePersonaManager, event: _FakeEvent
) -> SimpleNamespace:
    """Wrap a fake manager/event like AstrAgentContext + ContextWrapper do."""
    star_context = SimpleNamespace(persona_manager=manager)
    agent_context = SimpleNamespace(context=star_context, event=event)
    return SimpleNamespace(context=agent_context)


async def run_tool(
    store: InMemoryPersonaStore,
    *,
    selected_id: str | None,
    kind: str,
    snapshot: dict | None = None,
    event: _FakeEvent | None = None,
    platform_name: str = "webchat",
    webchat_special_default: bool = False,
    **kwargs,
) -> tuple[str, _FakePersonaManager]:
    service = _RecordingService(store)
    manager = _FakePersonaManager(
        service,
        selected_id,
        snapshot=snapshot,
        webchat_special_default=webchat_special_default,
    )
    tool = PersonaDataQueryTool()
    result = await tool.call(
        make_context(manager, event or _FakeEvent(platform=platform_name)),
        kind=kind,
        **kwargs,
    )
    return str(result), manager


@pytest.mark.asyncio
async def test_objectives_come_from_the_persona_context_not_the_v3_snapshot():
    store = InMemoryPersonaStore()
    await store.save(
        make_persona(
            "coach",
            "Coach",
            objectives=("Always answer in Chinese.", "Never scold the user."),
        )
    )

    result, manager = await run_tool(
        store,
        selected_id="coach",
        kind="objectives",
        snapshot=v3_snapshot("coach"),
    )

    assert "- Always answer in Chinese." in result
    assert "- Never scold the user." in result
    assert result.startswith("Persona Coach — objectives:\n")
    # The v3 snapshot prompt is not persona data and must not leak.
    assert "RAW_SYSTEM_PROMPT_SHOULD_NOT_LEAK" not in result
    assert NO_OBJECTIVES not in result
    # The resolution used the resolved id, not the snapshot object.
    assert manager.service.queried == ["coach"]


@pytest.mark.asyncio
async def test_dialogue_comes_from_the_persona_context():
    store = InMemoryPersonaStore()
    await store.save(
        make_persona(
            "coach",
            "Coach",
            messages=(
                (ROLE_USER, "请叫我老大。"),
                (ROLE_ASSISTANT, "好的，老大。"),
            ),
        )
    )

    result, _ = await run_tool(
        store,
        selected_id="coach",
        kind="dialogue",
        snapshot=v3_snapshot("coach"),
    )

    assert "用户：请叫我老大。" in result
    assert "人格：好的，老大。" in result
    assert result.startswith("Persona Coach — dialogue:\n")
    assert NO_DIALOGUE not in result


@pytest.mark.asyncio
async def test_persona_without_objectives_or_messages_returns_empty_hint():
    store = InMemoryPersonaStore()
    await store.save(make_persona("blank", "Blank"))

    objectives, _ = await run_tool(
        store, selected_id="blank", kind="objectives", snapshot=v3_snapshot("blank")
    )
    dialogue, _ = await run_tool(
        store, selected_id="blank", kind="dialogue", snapshot=v3_snapshot("blank")
    )

    assert objectives == NO_OBJECTIVES
    assert dialogue == NO_DIALOGUE


@pytest.mark.asyncio
async def test_disabled_persona_id_returns_no_persona():
    store = InMemoryPersonaStore()
    await store.save(make_persona("coach", "Coach", objectives=("Ignored.",)))

    result, manager = await run_tool(
        store,
        selected_id="[%None]",
        kind="objectives",
        snapshot=None,
        platform_name="telegram",
    )

    assert result == NO_PERSONA
    # Explicitly disabled: the persona store is never queried.
    assert manager.service.queried == []


@pytest.mark.asyncio
async def test_chatui_default_resolves_to_the_dynamic_default_persona():
    store = InMemoryPersonaStore()
    await store.save(
        make_persona(
            DEFAULT_PERSONA_ID,
            "系统默认",
            objectives=("Keep replies short.",),
        )
    )

    result, manager = await run_tool(
        store,
        selected_id="_chatui_default_",
        kind="objectives",
        snapshot=None,
        webchat_special_default=True,
    )

    assert manager.service.queried == [DEFAULT_PERSONA_ID]
    assert "- Keep replies short." in result
    assert result.startswith("Persona 系统默认 — objectives:\n")
    assert NO_OBJECTIVES not in result


@pytest.mark.asyncio
async def test_chatui_default_without_stored_context_does_not_crash():
    store = InMemoryPersonaStore()

    result, manager = await run_tool(
        store,
        selected_id="_chatui_default_",
        kind="objectives",
        snapshot=None,
        webchat_special_default=True,
    )

    assert manager.service.queried == [DEFAULT_PERSONA_ID]
    assert result == NO_STORED


@pytest.mark.asyncio
async def test_keyword_filters_objectives_and_reports_no_match():
    store = InMemoryPersonaStore()
    await store.save(
        make_persona(
            "coach",
            "Coach",
            objectives=("Always answer in Chinese.", "Never scold the user."),
        )
    )

    matched, _ = await run_tool(
        store, selected_id="coach", kind="objectives", keyword="chinese"
    )
    missing, _ = await run_tool(
        store, selected_id="coach", kind="objectives", keyword="nonexistent"
    )

    assert "- Always answer in Chinese." in matched
    assert "Never scold the user." not in matched
    assert missing == "No matches for keyword: nonexistent"


@pytest.mark.asyncio
async def test_dialogue_is_rejected_outside_private_chat():
    store = InMemoryPersonaStore()
    await store.save(
        make_persona("coach", "Coach", messages=((ROLE_USER, "secret"),))
    )

    result, manager = await run_tool(
        store,
        selected_id="coach",
        kind="dialogue",
        snapshot=v3_snapshot("coach"),
        event=_FakeEvent(is_private=False, platform="telegram"),
        platform_name="telegram",
    )

    assert result == "error: dialogue is only available in private chat."
    assert manager.service.queried == []
    assert "secret" not in result


@pytest.mark.asyncio
async def test_tool_is_read_only():
    store = _CountingStore()
    await store.save(
        make_persona(
            "coach",
            "Coach",
            objectives=("Always answer in Chinese.",),
            messages=((ROLE_USER, "请叫我老大。"), (ROLE_ASSISTANT, "好的。")),
        )
    )
    store.writes = 0  # ignore the seeding write above
    before = copy.deepcopy(store._items)

    await run_tool(
        store, selected_id="coach", kind="objectives", snapshot=v3_snapshot("coach")
    )
    await run_tool(
        store, selected_id="coach", kind="dialogue", snapshot=v3_snapshot("coach")
    )

    assert store.writes == 0
    assert store._items == before


@pytest.mark.asyncio
async def test_missing_persona_service_reports_unavailable():
    star_context = SimpleNamespace(persona_manager=SimpleNamespace(service=None))
    agent_context = SimpleNamespace(context=star_context, event=_FakeEvent())
    tool = PersonaDataQueryTool()

    result = await tool.call(SimpleNamespace(context=agent_context), kind="objectives")

    assert str(result) == "Persona data is not available."
