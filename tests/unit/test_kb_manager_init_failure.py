"""KnowledgeBaseManager must not fail open after a broken module initialization."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest


@pytest.mark.asyncio
async def test_initialize_failure_sets_error_and_rejects_retrieve():
    from astrbot.core.knowledge_base.kb_mgr import KnowledgeBaseManager

    manager = KnowledgeBaseManager.__new__(KnowledgeBaseManager)
    manager.kb_insts = {}
    manager.init_error = None
    manager._init_kb_database = AsyncMock(side_effect=ImportError("rank_bm25 missing"))

    await manager.initialize()

    assert manager.init_error is not None
    with pytest.raises(RuntimeError, match="知识库模块不可用"):
        await manager.retrieve("hello", ["kb"])
    with pytest.raises(RuntimeError, match="知识库模块不可用"):
        await manager.get_kb("kb")
