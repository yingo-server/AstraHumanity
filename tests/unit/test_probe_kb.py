"""Probe: knowledge-base retrieval writes one fact per call."""

from __future__ import annotations

import pytest

from astrbot.core.knowledge_base.kb_mgr import KnowledgeBaseManager


class _FakeManager(KnowledgeBaseManager):
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc

    async def _retrieve(self, **kwargs):
        if self._exc is not None:
            raise self._exc
        return self._result


@pytest.fixture
def fact_db(temp_db, monkeypatch):
    import astrbot.core as core

    monkeypatch.setattr(core, "db_helper", temp_db, raising=False)
    return temp_db


@pytest.mark.asyncio
async def test_kb_retrieval_records_ok_fact(fact_db):
    result = {"results": [{"kb_id": "k1"}, {"kb_id": "k2"}], "context_text": "x"}
    manager = _FakeManager(result=result)

    got = await manager.retrieve(query="怎么退款", kb_names=["售后库", "产品库"])

    assert got is result
    rows = await fact_db.list_fact_events(kind="kb_retrieval")
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "ok"
    assert row.reason is None
    assert row.payload["hits"] == 2
    assert row.payload["query_chars"] == 4
    assert row.payload["kb_names"] == ["售后库", "产品库"]
    assert row.payload["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_kb_retrieval_empty_result_is_flagged(fact_db):
    manager = _FakeManager(result=None)

    assert await manager.retrieve(query="q", kb_names=["kb"]) is None

    rows = await fact_db.list_fact_events(kind="kb_retrieval")
    assert rows[0].action == "empty"
    assert rows[0].payload["hits"] == 0


@pytest.mark.asyncio
async def test_kb_retrieval_error_is_recorded_and_reraised(fact_db):
    manager = _FakeManager(exc=ValueError("所有请求的知识库均不可用"))

    with pytest.raises(ValueError):
        await manager.retrieve(query="q", kb_names=["missing"])

    rows = await fact_db.list_fact_events(kind="kb_retrieval")
    assert len(rows) == 1
    assert rows[0].action == "error"
    assert rows[0].reason == "ValueError"
