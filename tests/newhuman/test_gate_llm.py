"""Gate G2 — independent, fail-closed LLM review gate with fact visibility.

Spec v2 §5.3: the LLM review gate must use its own provider list (a generator
outage must not take the reviewer down), must fail closed (no ``on_error:
pass`` release), and every degradation must be visible (``gate_degraded``
fact + WARNING log), while each verdict lands as a ``gate_decision`` fact.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.newhuman import PersonaContextService
from astrbot.core.newhuman.postprocess import Decision
from astrbot.core.newhuman.postprocess_hook import (
    FACT_GATE_DECISION,
    FACT_GATE_DEGRADED,
    GATE_LLM_STAGE,
    _degraded_action,
    _on_error_policy,
    _resolve_db_helper,
    gate_llm_enabled,
    gate_llm_provider_ids,
    postprocess_agent_response,
)
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore

pytestmark = pytest.mark.asyncio


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #


class _FactDB:
    """Records every fact-ledger write; can be told to explode."""

    def __init__(self, *, fail: bool = False) -> None:
        self.rows: list[dict] = []
        self.fail = fail

    async def insert_fact_event(self, **kwargs):
        if self.fail:
            raise RuntimeError("fact ledger down")
        self.rows.append(kwargs)
        return len(self.rows)

    def of_kind(self, kind: str) -> list[dict]:
        return [row for row in self.rows if row.get("kind") == kind]


class _PersonaMgr:
    def __init__(self, service, db_helper=None, persona_id: str = "p1") -> None:
        self.service = service
        self._raw_db = db_helper
        self._persona_id = persona_id

    async def resolve_selected_persona(self, *, umo, platform_name):
        return self._persona_id, {"name": self._persona_id, "prompt": ""}, False


class _Provider:
    def __init__(self, reply: str | None = None, *, role=None, exc=None) -> None:
        self.reply = reply
        self.role = role
        self.exc = exc
        self.calls = 0

    async def text_chat(self, prompt=None, system_prompt=None, **_):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(completion_text=self.reply, role=self.role)


def _ctx(mgr, *, config, by_id=None, fallback=None):
    async def get_using(umo):
        return fallback

    star = SimpleNamespace(
        persona_manager=mgr,
        get_config=lambda umo=None: config,
        get_provider_by_id=lambda pid: (by_id or {}).get(pid),
        get_using_provider_async=get_using,
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:group:1",
        get_platform_name=lambda: "qq_official",
    )
    return SimpleNamespace(context=star, event=event)


async def _service(tmp_path):
    store = SQLitePersonaStore(str(tmp_path / "data_v4.db"))
    service = PersonaContextService(store=store)
    await service.create_persona("p1", name="人格1")
    await service.append_requirement(
        "p1", "说话别太长", objective_text="用户希望回复简短。"
    )
    return service


def _gate_config(*, enabled=False, provider_ids=(), on_error=None):
    postprocess = {"enable": True}
    if on_error is not None:
        postprocess["on_error"] = on_error
    return {
        "newhuman": {
            "postprocess": postprocess,
            "gate": {"llm": {"enabled": enabled, "provider_ids": list(provider_ids)}},
        }
    }


# --------------------------------------------------------------------------- #
# 1. Config reading: gate list with legacy fallback
# --------------------------------------------------------------------------- #


async def test_gate_provider_ids_read_gate_list_first():
    config = {
        "newhuman": {
            "postprocess": {"provider_id": "legacy-single"},
            "gate": {"llm": {"provider_ids": ["g1", "g2"]}},
        }
    }
    star = SimpleNamespace(get_config=lambda umo=None: config)
    assert gate_llm_provider_ids(star, None) == ["g1", "g2"]
    assert gate_llm_enabled(star, None) is False


async def test_gate_provider_ids_fall_back_to_postprocess_provider_id():
    config = {"newhuman": {"postprocess": {"provider_id": "legacy-single"}}}
    star = SimpleNamespace(get_config=lambda umo=None: config)
    assert gate_llm_provider_ids(star, None) == ["legacy-single"]
    # Nothing configured at all -> empty list (legacy active-provider path).
    assert gate_llm_provider_ids(SimpleNamespace(get_config=lambda umo=None: {})) == []


async def test_gate_provider_ids_accept_string_and_dedupe():
    config = {
        "newhuman": {
            "gate": {"llm": {"enabled": True, "provider_ids": "a, b;a, ,c"}},
        }
    }
    star = SimpleNamespace(get_config=lambda umo=None: config)
    assert gate_llm_provider_ids(star, None) == ["a", "b", "c"]
    assert gate_llm_enabled(star, None) is True


async def test_gate_enabled_with_malformed_section_is_off():
    config = {"newhuman": {"gate": "junk"}}
    star = SimpleNamespace(get_config=lambda umo=None: config)
    assert gate_llm_enabled(star, None) is False
    assert gate_llm_provider_ids(star, None) == []


# --------------------------------------------------------------------------- #
# 2. Provider selection: ordered list
# --------------------------------------------------------------------------- #


async def test_first_provider_missing_falls_to_second(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    second = _Provider('{"decision": "pass"}')
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["ghost", "p2"]),
        by_id={"p2": second},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.PASS
    assert second.calls == 1
    assert response.completion_text == "在啊。"
    decisions = db.of_kind(FACT_GATE_DECISION)
    assert [row["action"] for row in decisions] == ["release"]
    assert decisions[0]["stage"] == GATE_LLM_STAGE
    assert decisions[0]["trust"] == "system"
    assert db.of_kind(FACT_GATE_DEGRADED) == []


async def test_first_provider_error_fails_over_to_second(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    broken = _Provider(exc=RuntimeError("provider down"))
    healthy = _Provider('{"decision": "pass"}')
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1", "p2"]),
        by_id={"p1": broken, "p2": healthy},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.PASS
    assert broken.calls >= 1
    assert healthy.calls >= 1
    assert [row["action"] for row in db.of_kind(FACT_GATE_DECISION)] == ["release"]
    assert db.of_kind(FACT_GATE_DEGRADED) == []


# --------------------------------------------------------------------------- #
# 3. All providers unavailable -> REFUSE + gate_degraded
# --------------------------------------------------------------------------- #


async def test_all_gate_providers_missing_refuses_and_records_degraded(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    shared = _Provider('{"decision": "pass"}')
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["ghost-a", "ghost-b"]),
        by_id={},
        fallback=shared,
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REFUSE
    assert result.parsed is False
    assert response.completion_text == ""
    # G2 is enabled: the generator's provider is never borrowed.
    assert shared.calls == 0
    degraded = db.of_kind(FACT_GATE_DEGRADED)
    assert len(degraded) == 1
    assert degraded[0]["action"] == "unavailable"
    assert degraded[0]["stage"] == GATE_LLM_STAGE
    assert "gate provider unavailable" in degraded[0]["reason"]
    # The refuse verdict is counted too.
    assert [row["action"] for row in db.of_kind(FACT_GATE_DECISION)] == ["refuse"]


async def test_gate_enabled_without_provider_ids_fails_closed(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    shared = _Provider('{"decision": "pass"}')
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=[]),
        by_id={},
        fallback=shared,
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REFUSE
    assert shared.calls == 0
    degraded = db.of_kind(FACT_GATE_DEGRADED)
    assert len(degraded) == 1
    assert degraded[0]["action"] == "unavailable"
    assert "not configured" in degraded[0]["reason"]


async def test_gate_timeout_refuses_with_timeout_action(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    slow = _Provider(exc=TimeoutError("reviewer timed out"))
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"]),
        by_id={"p1": slow},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REFUSE
    assert response.completion_text == ""
    degraded = db.of_kind(FACT_GATE_DEGRADED)
    assert len(degraded) == 1
    assert degraded[0]["action"] == "timeout"


async def test_gate_provider_error_refuses_with_error_action(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    broken = _Provider(role="err", reply="")
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"]),
        by_id={"p1": broken},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REFUSE
    assert broken.calls >= 1
    degraded = db.of_kind(FACT_GATE_DEGRADED)
    assert len(degraded) == 1
    assert degraded[0]["action"] == "error"
    assert degraded[0]["stage"] == GATE_LLM_STAGE


async def test_gate_unparsable_verdict_refuses_and_records_unparseable(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    chatty = _Provider("我觉得没问题，可以直接发。")
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"]),
        by_id={"p1": chatty},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REFUSE
    assert response.completion_text == ""
    degraded = db.of_kind(FACT_GATE_DEGRADED)
    assert len(degraded) == 1
    assert degraded[0]["action"] == "unparseable"


# --------------------------------------------------------------------------- #
# 4. on_error=pass is no longer honoured
# --------------------------------------------------------------------------- #


async def test_on_error_pass_is_refused(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    broken = _Provider(role="err", reply="")
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"], on_error="pass"),
        by_id={"p1": broken},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REFUSE
    assert response.completion_text == ""
    assert len(db.of_kind(FACT_GATE_DEGRADED)) == 1


async def test_on_error_policy_is_refuse_only(caplog):
    assert _on_error_policy({"on_error": "pass"}) == "refuse"
    assert _on_error_policy({"on_error": "refuse"}) == "refuse"
    assert _on_error_policy({"on_error": "explode"}) == "refuse"
    assert _on_error_policy({}) == "refuse"
    assert _on_error_policy({"on_error": None}) == "refuse"
    assert any("on_error" in rec.getMessage() for rec in caplog.records)


# --------------------------------------------------------------------------- #
# 5. Verdict facts
# --------------------------------------------------------------------------- #


async def test_gate_pass_records_release_decision(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    provider = _Provider('{"decision": "pass"}')
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"]),
        by_id={"p1": provider},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.PASS
    rows = db.of_kind(FACT_GATE_DECISION)
    assert len(rows) == 1
    assert rows[0]["action"] == "release"
    assert rows[0]["stage"] == GATE_LLM_STAGE
    assert rows[0]["umo"] == "qq:group:1"
    assert rows[0]["payload"]["decision"] == "pass"
    assert rows[0]["payload"]["degraded"] is False


async def test_gate_rewrite_records_rewrite_decision(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    provider = _Provider('{"decision": "rewrite", "text": "嗯。", "reason": "太长"}')
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"]),
        by_id={"p1": provider},
    )
    response = SimpleNamespace(
        completion_text="嗯，好的呀，我明白了。", result_chain=None
    )

    result = await postprocess_agent_response(ctx, response)

    assert result is not None and result.decision is Decision.REWRITE
    assert response.completion_text == "嗯。"
    rows = db.of_kind(FACT_GATE_DECISION)
    assert [row["action"] for row in rows] == ["rewrite"]


async def test_no_gate_facts_when_postprocess_is_disabled(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB()
    mgr = _PersonaMgr(service, db)
    provider = _Provider('{"decision": "pass"}')
    config = {
        "newhuman": {
            "postprocess": {"enable": False},
            "gate": {"llm": {"enabled": True, "provider_ids": ["p1"]}},
        }
    }
    ctx = _ctx(mgr, config=config, by_id={"p1": provider})
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    assert await postprocess_agent_response(ctx, response) is None
    assert db.rows == []
    assert provider.calls == 0


async def test_gate_fact_write_failure_never_breaks_the_gate(tmp_path):
    service = await _service(tmp_path)
    db = _FactDB(fail=True)
    mgr = _PersonaMgr(service, db)
    broken = _Provider(role="err", reply="")
    ctx = _ctx(
        mgr,
        config=_gate_config(enabled=True, provider_ids=["p1"]),
        by_id={"p1": broken},
    )
    response = SimpleNamespace(completion_text="在啊。", result_chain=None)

    result = await postprocess_agent_response(ctx, response)

    # Fail-closed verdict still holds even though the ledger write failed.
    assert result is not None and result.decision is Decision.REFUSE
    assert response.completion_text == ""
    assert db.rows == []


# --------------------------------------------------------------------------- #
# 6. Small helpers
# --------------------------------------------------------------------------- #


async def test_degraded_action_classification():
    assert _degraded_action("postprocess timeout") == "timeout"
    assert _degraded_action("unparsable postprocess output") == "unparseable"
    assert _degraded_action("persona not found") == "unavailable"
    assert _degraded_action("postprocess error") == "error"
    assert _degraded_action("") == "error"


async def test_db_helper_resolution_prefers_manager_and_service():
    raw = object()
    assert _resolve_db_helper(None, SimpleNamespace(db_helper=raw)) is raw
    assert _resolve_db_helper(None, SimpleNamespace(_raw_db=raw)) is raw
    service_db = object()
    mgr = SimpleNamespace(service=SimpleNamespace(db_helper=service_db))
    assert _resolve_db_helper(None, mgr) is service_db
