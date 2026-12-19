"""SQLite-backed :class:`~.store.PersonaStore` for the dynamic persona layer.

The persona layer lives in the same SQLite database as AstrBot
(``data_v4.db``) but in its own ``nh_*`` tables, so the old ``personas``
table can be dropped later without touching these rows.

Tables (all created with ``CREATE TABLE IF NOT EXISTS`` on first use):

* ``nh_personas``           — one row per persona: name + prompt overrides
* ``nh_persona_messages``   — context A: the persona conversation messages
* ``nh_persona_objectives`` — notes O: one objective statement per requirement round

Only ``aiosqlite`` is required (no SQLAlchemy/SQLModel), which keeps the
store usable from tests and lightweight tooling as well.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

import aiosqlite

from .models import PersonaContext, PersonaMessage, PersonaObjective

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nh_personas (
    persona_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    base_prompt TEXT,
    chat_prefix_prompt TEXT,
    postprocess_prompt TEXT,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS nh_persona_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE (persona_id, seq)
);

CREATE TABLE IF NOT EXISTS nh_persona_objectives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    round_index INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE (persona_id, seq)
);

CREATE INDEX IF NOT EXISTS ix_nh_persona_messages_persona
    ON nh_persona_messages (persona_id, seq);
CREATE INDEX IF NOT EXISTS ix_nh_persona_objectives_persona
    ON nh_persona_objectives (persona_id, seq);
"""


def _row_to_message(row: aiosqlite.Row) -> PersonaMessage:
    return PersonaMessage(
        role=row["role"],
        content=row["content"],
        seq=int(row["seq"]),
        created_at=row["created_at"] or "",
    )


def _row_to_objective(row: aiosqlite.Row) -> PersonaObjective:
    return PersonaObjective(
        text=row["text"],
        round_index=int(row["round_index"] or 0),
        seq=int(row["seq"]),
        created_at=row["created_at"] or "",
    )


def _row_to_persona(
    row: aiosqlite.Row,
    messages: list[PersonaMessage],
    objectives: list[PersonaObjective],
) -> PersonaContext:
    return PersonaContext(
        persona_id=row["persona_id"],
        name=row["name"] or "",
        messages=messages,
        objectives=objectives,
        base_prompt=row["base_prompt"],
        chat_prefix_prompt=row["chat_prefix_prompt"],
        postprocess_prompt=row["postprocess_prompt"],
        created_at=row["created_at"] or "",
        updated_at=row["updated_at"] or "",
    )


class SQLitePersonaStore:
    """Async persona store over a SQLite database file."""

    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path)
        self._initialized = False
        self._init_lock = asyncio.Lock()

    @asynccontextmanager
    async def _connect(self):
        db = await aiosqlite.connect(self.db_path, isolation_level=None)
        try:
            # Explicit transaction control: BEGIN IMMEDIATE / COMMIT / ROLLBACK.
            await db.execute("PRAGMA busy_timeout=30000")
            yield db
        finally:
            await db.close()

    async def initialize(self) -> None:
        """Create the ``nh_*`` tables if they do not exist yet."""
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            async with self._connect() as db:
                await db.execute("PRAGMA journal_mode=WAL")
                await db.executescript(_SCHEMA)
            self._initialized = True

    async def list(self) -> list[PersonaContext]:
        await self.initialize()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (
                await db.execute(
                    "SELECT * FROM nh_personas ORDER BY created_at, persona_id"
                )
            ).fetchall()
            if not rows:
                return []
            messages: dict[str, list[PersonaMessage]] = {}
            for msg in await (
                await db.execute(
                    "SELECT * FROM nh_persona_messages ORDER BY persona_id, seq"
                )
            ).fetchall():
                messages.setdefault(msg["persona_id"], []).append(
                    _row_to_message(msg)
                )
            objectives: dict[str, list[PersonaObjective]] = {}
            for obj in await (
                await db.execute(
                    "SELECT * FROM nh_persona_objectives ORDER BY persona_id, seq"
                )
            ).fetchall():
                objectives.setdefault(obj["persona_id"], []).append(
                    _row_to_objective(obj)
                )
        return [
            _row_to_persona(
                row,
                messages.get(row["persona_id"], []),
                objectives.get(row["persona_id"], []),
            )
            for row in rows
        ]

    async def get(self, persona_id: str) -> PersonaContext | None:
        await self.initialize()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (
                await db.execute(
                    "SELECT * FROM nh_personas WHERE persona_id = ?", (persona_id,)
                )
            ).fetchone()
            if row is None:
                return None
            messages = [
                _row_to_message(m)
                for m in await (
                    await db.execute(
                        "SELECT * FROM nh_persona_messages WHERE persona_id = ? "
                        "ORDER BY seq",
                        (persona_id,),
                    )
                ).fetchall()
            ]
            objectives = [
                _row_to_objective(o)
                for o in await (
                    await db.execute(
                        "SELECT * FROM nh_persona_objectives WHERE persona_id = ? "
                        "ORDER BY seq",
                        (persona_id,),
                    )
                ).fetchall()
            ]
        return _row_to_persona(row, messages, objectives)

    async def save(self, persona: PersonaContext) -> None:
        """Insert or replace one persona (messages/objectives replaced as a set)."""
        await self.initialize()
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    "INSERT INTO nh_personas (persona_id, name, base_prompt, "
                    "chat_prefix_prompt, postprocess_prompt, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(persona_id) DO UPDATE SET "
                    "name = excluded.name, base_prompt = excluded.base_prompt, "
                    "chat_prefix_prompt = excluded.chat_prefix_prompt, "
                    "postprocess_prompt = excluded.postprocess_prompt, "
                    "created_at = excluded.created_at, "
                    "updated_at = excluded.updated_at",
                    (
                        persona.persona_id,
                        persona.name,
                        persona.base_prompt,
                        persona.chat_prefix_prompt,
                        persona.postprocess_prompt,
                        persona.created_at,
                        persona.updated_at,
                    ),
                )
                await db.execute(
                    "DELETE FROM nh_persona_messages WHERE persona_id = ?",
                    (persona.persona_id,),
                )
                if persona.messages:
                    await db.executemany(
                        "INSERT INTO nh_persona_messages "
                        "(persona_id, seq, role, content, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [
                            (
                                persona.persona_id,
                                m.seq,
                                m.role,
                                m.content,
                                m.created_at,
                            )
                            for m in persona.messages
                        ],
                    )
                await db.execute(
                    "DELETE FROM nh_persona_objectives WHERE persona_id = ?",
                    (persona.persona_id,),
                )
                if persona.objectives:
                    await db.executemany(
                        "INSERT INTO nh_persona_objectives "
                        "(persona_id, seq, round_index, text, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [
                            (
                                persona.persona_id,
                                o.seq,
                                o.round_index,
                                o.text,
                                o.created_at,
                            )
                            for o in persona.objectives
                        ],
                    )
                await db.execute("COMMIT")
            except BaseException:
                await db.execute("ROLLBACK")
                raise

    async def delete(self, persona_id: str) -> None:
        await self.initialize()
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                for table in (
                    "nh_persona_messages",
                    "nh_persona_objectives",
                    "nh_personas",
                ):
                    await db.execute(
                        f"DELETE FROM {table} WHERE persona_id = ?", (persona_id,)
                    )
                await db.execute("COMMIT")
            except BaseException:
                await db.execute("ROLLBACK")
                raise


def default_data_v4_path() -> str:
    from astrbot.core.utils.astrbot_path import get_astrbot_data_path
    return os.path.join(get_astrbot_data_path(), "data_v4.db")


def open_default_store() -> SQLitePersonaStore:
    return SQLitePersonaStore(default_data_v4_path())
