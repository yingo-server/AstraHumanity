"""SQLite-backed :class:`~.store.PersonaStore` for the dynamic persona layer.

The persona layer lives in the same SQLite database as AstrBot
(``data_v4.db``) but in its own ``nh_*`` tables, so the old ``personas``
table can be dropped later without touching these rows.

Tables (created on first use; column additions are reconciled via ``PRAGMA table_info``):

* ``nh_personas``           — one row per persona: name, prompt overrides,
  legacy attributes (JSON) and timestamps
* ``nh_persona_messages``   — context A: the persona conversation messages
* ``nh_persona_objectives`` — notes O: one objective statement per requirement round

Only ``aiosqlite`` is required (no SQLAlchemy/SQLModel), which keeps the
store usable from tests and lightweight tooling as well.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from typing import Any

import aiosqlite

from ._log import get_logger
from .models import PersonaContext, PersonaMessage, PersonaObjective
from .service import PersonaAlreadyExistsError, PersonaNotFoundError

logger = get_logger(__name__)

# Bump when nh_* tables need a non-additive migration step.
_NH_SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nh_personas (
    persona_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    base_prompt TEXT,
    chat_prefix_prompt TEXT,
    postprocess_prompt TEXT,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}'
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

CREATE TABLE IF NOT EXISTS nh_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def _normalise_seqs(items: list) -> list[int]:
    """Keep provided positive unique seqs; otherwise number 1..n."""
    seqs = [getattr(item, "seq", 0) for item in items]
    if all(isinstance(seq, int) and seq > 0 for seq in seqs) and len(set(seqs)) == len(
        seqs
    ):
        return seqs
    return list(range(1, len(items) + 1))


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


async def _quiet_rollback(db: aiosqlite.Connection) -> None:
    try:
        await db.execute("ROLLBACK")
    except Exception:  # pragma: no cover - rollback failure must not mask cause
        logger.debug("newhuman store rollback failed", exc_info=True)


def _columns(row: aiosqlite.Row) -> set[str]:
    keys = getattr(row, "keys", None)
    return set(keys()) if callable(keys) else set()


def _load_extra(row: aiosqlite.Row) -> dict:
    if "extra_json" not in _columns(row):
        return {}
    raw = row["extra_json"] or "{}"
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        logger.warning(
            "newhuman store: ignored corrupt extra_json for %s", row["persona_id"]
        )
        return {}
    return data if isinstance(data, dict) else {}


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
        extra=_load_extra(row),
    )


class SQLitePersonaStore:
    """Async persona store over a SQLite database file."""

    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path)
        self._initialized = False
        self._init_lock = asyncio.Lock()

    @asynccontextmanager
    async def _connect(self):
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        db = await aiosqlite.connect(self.db_path, isolation_level=None)
        try:
            # Explicit transaction control: BEGIN IMMEDIATE / COMMIT / ROLLBACK.
            await db.execute("PRAGMA busy_timeout=30000")
            yield db
        finally:
            await db.close()

    async def _migrate(self, db: aiosqlite.Connection) -> None:
        """Bring an existing ``nh_*`` schema up to date (idempotent).

        The ``user_version`` pragma is database-global and shared with the host
        and other plugins, so this module never reads or writes it.  Missing
        columns are detected with ``PRAGMA table_info`` and added in place.
        """
        info = await (await db.execute("PRAGMA table_info(nh_personas)")).fetchall()
        columns = {row[1] for row in info}
        additions = {
            "name": "TEXT NOT NULL DEFAULT ''",
            "base_prompt": "TEXT",
            "chat_prefix_prompt": "TEXT",
            "postprocess_prompt": "TEXT",
            "created_at": "TEXT NOT NULL DEFAULT ''",
            "updated_at": "TEXT NOT NULL DEFAULT ''",
            "extra_json": "TEXT NOT NULL DEFAULT '{}'",
        }
        if columns:
            for column, ddl in additions.items():
                if column not in columns:
                    try:
                        await db.execute(
                            f"ALTER TABLE nh_personas ADD COLUMN {column} {ddl}"
                        )
                    except aiosqlite.OperationalError as exc:
                        if "duplicate column" not in str(exc).lower():
                            raise
        await db.execute(
            "INSERT INTO nh_meta (key, value) VALUES ('nh_schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(_NH_SCHEMA_VERSION),),
        )

    async def initialize(self) -> None:
        """Create / migrate the ``nh_*`` tables if needed."""
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            async with self._connect() as db:
                await db.execute("PRAGMA journal_mode=WAL")
                await db.executescript(_SCHEMA)
                await self._migrate(db)
            self._initialized = True

    async def load_legacy_personas(
        self,
    ) -> list[tuple[str, str | None, dict[str, Any]]] | None:
        """Read legacy ``personas`` rows through the store connection.

        Returns ``None`` once the one-time migration marker is set.  The store
        remains the sole owner of ``nh_meta`` and uses the same connection
        settings/transaction discipline as other persona writes.
        """
        await self.initialize()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            try:
                row = await (
                    await db.execute(
                        "SELECT value FROM nh_meta WHERE key = 'legacy_personas_migrated'"
                    )
                ).fetchone()
                if row is not None and row[0] == "1":
                    await db.execute("COMMIT")
                    return None
                exists = await (
                    await db.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'personas'"
                    )
                ).fetchone()
                if exists is None:
                    await db.execute("COMMIT")
                    return []
                cols = {
                    r[1]
                    for r in await (
                        await db.execute("PRAGMA table_info(personas)")
                    ).fetchall()
                }
                wanted = (
                    "persona_id",
                    "system_prompt",
                    "begin_dialogs",
                    "tools",
                    "skills",
                    "custom_error_message",
                    "folder_id",
                    "sort_order",
                )
                select = ", ".join(c for c in wanted if c in cols)
                order = " ORDER BY id" if "id" in cols else ""
                rows = []
                if "persona_id" in cols and select:
                    rows = await (
                        await db.execute(f"SELECT {select} FROM personas{order}")
                    ).fetchall()
                await db.execute("COMMIT")
            except BaseException:
                await _quiet_rollback(db)
                raise

        def loads(value: Any) -> Any:
            if value is None or isinstance(value, (list, dict)):
                return value
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return None

        imported: list[tuple[str, str | None, dict[str, Any]]] = []
        seen: set[str] = set()
        for raw in rows:
            pid = str(raw["persona_id"] or "").strip()
            if not pid or pid in seen:
                continue
            seen.add(pid)
            extra: dict[str, Any] = {}
            keys = set(raw.keys())
            for key in ("begin_dialogs", "tools", "skills"):
                if key in keys:
                    parsed = loads(raw[key])
                    if parsed is not None:
                        extra[key] = parsed
            if (
                "custom_error_message" in keys
                and raw["custom_error_message"] is not None
            ):
                extra["custom_error_message"] = raw["custom_error_message"]
            if "folder_id" in keys and raw["folder_id"] is not None:
                extra["folder_id"] = raw["folder_id"]
            if "sort_order" in keys and raw["sort_order"] is not None:
                try:
                    extra["sort_order"] = int(raw["sort_order"])
                except (TypeError, ValueError):
                    pass
            prompt = str(raw["system_prompt"] or "") if "system_prompt" in keys else ""
            imported.append((pid, prompt, extra))
        return imported

    async def mark_legacy_personas_migrated(self) -> None:
        """Persist the one-time legacy persona import marker."""
        await self.initialize()
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    "INSERT INTO nh_meta (key, value) VALUES ('legacy_personas_migrated', '1') "
                    "ON CONFLICT(key) DO UPDATE SET value = '1'"
                )
                await db.execute("COMMIT")
            except BaseException:
                await _quiet_rollback(db)
                raise

    async def list(self) -> list[PersonaContext]:
        await self.initialize()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            try:
                rows = await (
                    await db.execute(
                        "SELECT * FROM nh_personas ORDER BY created_at, rowid"
                    )
                ).fetchall()
                if not rows:
                    await db.execute("COMMIT")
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
                await db.execute("COMMIT")
            except BaseException:
                await _quiet_rollback(db)
                raise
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
            await db.execute("BEGIN")
            try:
                row = await (
                    await db.execute(
                        "SELECT * FROM nh_personas WHERE persona_id = ?", (persona_id,)
                    )
                ).fetchone()
                if row is None:
                    await db.execute("COMMIT")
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
                await db.execute("COMMIT")
            except BaseException:
                await _quiet_rollback(db)
                raise
        return _row_to_persona(row, messages, objectives)

    async def update_metadata(
        self,
        persona_id: str,
        *,
        name: str | None = None,
        base_prompt: str | None = None,
        clear_base_prompt: bool = False,
        chat_prefix_prompt: str | None = None,
        clear_chat_prefix_prompt: bool = False,
        postprocess_prompt: str | None = None,
        clear_postprocess_prompt: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Atomically update metadata fields without touching A/O messages."""
        await self.initialize()
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = ?")
            params.append(name)
        if clear_base_prompt or base_prompt is not None:
            sets.append("base_prompt = ?")
            params.append(None if clear_base_prompt else base_prompt)
        if clear_chat_prefix_prompt or chat_prefix_prompt is not None:
            sets.append("chat_prefix_prompt = ?")
            params.append(None if clear_chat_prefix_prompt else chat_prefix_prompt)
        if clear_postprocess_prompt or postprocess_prompt is not None:
            sets.append("postprocess_prompt = ?")
            params.append(None if clear_postprocess_prompt else postprocess_prompt)
        if extra:
            try:
                extra_json = json.dumps(extra, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"persona extra for {persona_id!r} is not JSON-serialisable"
                ) from exc
            sets.append("extra_json = json_patch(COALESCE(extra_json, '{}'), ?)")
            params.append(extra_json)
        if not sets:
            return
        sets.append("updated_at = ?")
        params.append(_stamp())
        params.append(persona_id)
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                cursor = await db.execute(
                    f"UPDATE nh_personas SET {', '.join(sets)} WHERE persona_id = ?",
                    params,
                )
                if cursor.rowcount == 0:
                    await _quiet_rollback(db)
                    raise PersonaNotFoundError(persona_id)
                await db.execute("COMMIT")
            except BaseException:
                await _quiet_rollback(db)
                raise

    async def create(self, persona: PersonaContext) -> None:
        """Insert one persona, failing with PersonaAlreadyExistsError on conflict."""
        await self.initialize()
        created = persona.created_at or _stamp()
        updated = persona.updated_at or created
        extra_json = _extra_json_for(persona)
        try:
            async with self._connect() as db:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    await db.execute(
                        "INSERT INTO nh_personas (persona_id, name, base_prompt, "
                        "chat_prefix_prompt, postprocess_prompt, created_at, "
                        "updated_at, extra_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            persona.persona_id,
                            persona.name,
                            persona.base_prompt,
                            persona.chat_prefix_prompt,
                            persona.postprocess_prompt,
                            created,
                            updated,
                            extra_json,
                        ),
                    )
                    await _replace_context_rows(db, persona)
                    await db.execute("COMMIT")
                except BaseException:
                    await _quiet_rollback(db)
                    raise
        except aiosqlite.IntegrityError as exc:
            raise PersonaAlreadyExistsError(
                f"Persona {persona.persona_id!r} already exists."
            ) from exc

    async def save(self, persona: PersonaContext) -> None:
        """Insert or replace one persona (messages/objectives replaced as a set)."""
        await self.initialize()
        created = persona.created_at or _stamp()
        updated = persona.updated_at or created
        extra_json = _extra_json_for(persona)
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    "INSERT INTO nh_personas (persona_id, name, base_prompt, "
                    "chat_prefix_prompt, postprocess_prompt, created_at, updated_at, "
                    "extra_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(persona_id) DO UPDATE SET "
                    "name = excluded.name, base_prompt = excluded.base_prompt, "
                    "chat_prefix_prompt = excluded.chat_prefix_prompt, "
                    "postprocess_prompt = excluded.postprocess_prompt, "
                    "updated_at = excluded.updated_at, "
                    "extra_json = excluded.extra_json",
                    (
                        persona.persona_id,
                        persona.name,
                        persona.base_prompt,
                        persona.chat_prefix_prompt,
                        persona.postprocess_prompt,
                        created,
                        updated,
                        extra_json,
                    ),
                )
                await _replace_context_rows(db, persona)
                await db.execute("COMMIT")
            except BaseException:
                await _quiet_rollback(db)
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
                await _quiet_rollback(db)
                raise


def _extra_json_for(persona: PersonaContext) -> str:
    if not isinstance(persona.extra, dict):
        raise ValueError(f"persona extra for {persona.persona_id!r} must be a dict")
    try:
        return json.dumps(persona.extra, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"persona extra for {persona.persona_id!r} is not JSON-serialisable"
        ) from exc


async def _replace_context_rows(db: Any, persona: PersonaContext) -> None:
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
                    seq,
                    message.role,
                    message.content,
                    message.created_at,
                )
                for seq, message in zip(
                    _normalise_seqs(persona.messages),
                    persona.messages,
                    strict=True,
                )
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
                    seq,
                    objective.round_index,
                    objective.text,
                    objective.created_at,
                )
                for seq, objective in zip(
                    _normalise_seqs(persona.objectives),
                    persona.objectives,
                    strict=True,
                )
            ],
        )


def default_data_v4_path() -> str:
    from astrbot.core.utils.astrbot_path import get_astrbot_data_path

    return os.path.join(get_astrbot_data_path(), "data_v4.db")


def open_default_store() -> SQLitePersonaStore:
    return SQLitePersonaStore(default_data_v4_path())
