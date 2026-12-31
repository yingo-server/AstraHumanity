"""Upgrading an existing AstrBot DB must keep legacy personas usable."""

import json
import sqlite3

import pytest

from astrbot.core.newhuman.manager import NewPersonaManager
from astrbot.core.newhuman.sqlite_store import SQLitePersonaStore


def _seed_legacy(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """CREATE TABLE personas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                persona_id VARCHAR(255) NOT NULL,
                system_prompt TEXT NOT NULL,
                begin_dialogs JSON,
                tools JSON,
                skills JSON,
                custom_error_message TEXT,
                folder_id VARCHAR(36),
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            )"""
        )
        conn.execute(
            "INSERT INTO personas (persona_id, system_prompt, begin_dialogs, tools, "
            "skills, custom_error_message, folder_id, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "cat",
                "你是一只说话简短的猫娘。",
                json.dumps(["你好", "喵~"]),
                json.dumps(["t1"]),
                None,
                "出错了喵",
                "f1",
                3,
            ),
        )
        conn.execute(
            "INSERT INTO personas (persona_id, system_prompt) VALUES (?, ?)",
            ("default", "你是用户的专属助手。"),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_legacy_personas_imported_once(tmp_path):
    db_path = str(tmp_path / "data_v4.db")
    _seed_legacy(db_path)
    manager = NewPersonaManager(store=SQLitePersonaStore(db_path))
    await manager.initialize()

    cat = await manager.get_persona("cat")
    assert cat is not None
    assert cat.system_prompt == "你是一只说话简短的猫娘。"
    assert cat.begin_dialogs == ["你好", "喵~"]
    assert cat.tools == ["t1"]
    assert cat.skills is None
    assert cat.custom_error_message == "出错了喵"
    assert cat.folder_id == "f1"
    assert cat.sort_order == 3
    assert "你是一只说话简短的猫娘。" in cat.rendered_prompt

    default = await manager.get_persona("default")
    assert default is not None
    assert default.system_prompt == "你是用户的专属助手。"

    # Deleting an imported persona must not resurrect it on the next start.
    await manager.delete_persona("cat")
    restarted = NewPersonaManager(store=SQLitePersonaStore(db_path))
    await restarted.initialize()
    with pytest.raises(ValueError):
        await restarted.get_persona("cat")
    assert await restarted.get_persona("default") is not None


@pytest.mark.asyncio
async def test_failed_legacy_persona_is_retried_on_next_start(tmp_path):
    db_path = str(tmp_path / "data_v4.db")
    _seed_legacy(db_path)
    manager = NewPersonaManager(store=SQLitePersonaStore(db_path))
    original = manager.service.create_persona
    failed = False

    async def flaky_create(pid, *args, **kwargs):
        nonlocal failed
        if pid == "cat" and not failed:
            failed = True
            raise RuntimeError("transient legacy import failure")
        return await original(pid, *args, **kwargs)

    manager.service.create_persona = flaky_create
    await manager.initialize()
    with pytest.raises(ValueError):
        await manager.get_persona("cat")

    restarted = NewPersonaManager(store=SQLitePersonaStore(db_path))
    await restarted.initialize()
    assert (
        await restarted.get_persona("cat")
    ).system_prompt == "你是一只说话简短的猫娘。"
