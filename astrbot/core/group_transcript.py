"""GroupTranscript: the single read model for "what happened in this group".

Group chat sync (hot/cold snapshots), the reviewer's context and any later
feature that needs recent group messages must read them from here, so they all
see the same rows in the same order. The store beneath is
``platform_message_history`` (the bottom fact layer); this class only knows how
to ask it the right questions.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from astrbot.core.message.render import render_history_row
from astrbot.core.platform.message_session import platform_id_of

#: Upper bound for one page of history rows (matches the manager's page size).
MAX_PAGE_SIZE = 200


def _as_utc_naive(value: Any) -> datetime | None:
    """Normalize a stored timestamp (naive UTC or aware) to naive UTC."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


class GroupTranscript:
    """Read-only view over one group session's persisted message history."""

    def __init__(self, history_manager: Any) -> None:
        self._manager = history_manager

    @property
    def available(self) -> bool:
        return self._manager is not None

    async def recent(self, umo: str, limit: int = 10) -> list:
        """Return up to ``limit`` most recent rows, oldest first.

        Raises whatever the store raises; callers that must not fail a turn
        catch and log instead.
        """
        if self._manager is None or not umo:
            return []
        try:
            limit_int = int(limit)
        except (TypeError, ValueError):
            limit_int = 0
        page_size = max(1, min(limit_int or 1, MAX_PAGE_SIZE))
        rows = await self._manager.get(
            platform_id=platform_id_of(umo),
            user_id=umo,
            page_size=page_size,
        )
        return list(rows)[-page_size:]

    async def window(self, umo: str, minutes: int = 10, limit: int = 50) -> list:
        """Return recent rows whose ``created_at`` falls inside the last N minutes.

        Rows with no usable timestamp are dropped from a window (they cannot be
        placed on the timeline); use :meth:`recent` when ordering by time is not
        needed.
        """
        rows = await self.recent(umo, limit=limit)
        try:
            span = max(1, int(minutes))
        except (TypeError, ValueError):
            span = 1
        cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=span)
        kept: list = []
        for row in rows:
            stamp = _as_utc_naive(getattr(row, "created_at", None))
            if stamp is not None and stamp >= cutoff:
                kept.append(row)
        return kept

    @staticmethod
    def lines(rows: list) -> list[str]:
        """Render rows as context lines (``#id [who]: text``)."""
        return [render_history_row(row) for row in rows]
