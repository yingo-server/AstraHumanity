"""Canonical message rendering: chain <-> structured parts <-> plain text.

Every place that turns a message into text (history rows, quoted replies,
reviewer context) must go through this module, so the three paths can never
drift apart on how media, mentions or quotes are rendered.
"""

from __future__ import annotations

from datetime import UTC
from typing import Any

from astrbot.core.message.components import (
    At,
    AtAll,
    Face,
    File,
    Forward,
    Image,
    Plain,
    Record,
    Reply,
    Video,
)


def chain_to_parts(chain: list[Any] | None) -> list[dict]:
    """Convert message components into the persisted, platform-neutral parts.

    Media and unknown components become plain placeholder text so no private
    path or binary payload is ever persisted.
    """
    parts: list[dict] = []
    for component in chain or []:
        ctype = getattr(component, "type", None)
        type_name = getattr(ctype, "value", None) or str(ctype)
        if isinstance(component, Plain):
            text = str(getattr(component, "text", ""))
            if text:
                parts.append({"type": "plain", "text": text})
            continue
        if isinstance(component, Image | Record | Video | File):
            parts.append({"type": "plain", "text": f"[{type_name}]"})
        elif isinstance(component, At):
            parts.append(
                {
                    "type": "at",
                    "user_id": str(getattr(component, "qq", "")),
                    "name": str(getattr(component, "name", "") or ""),
                }
            )
        elif isinstance(component, Reply):
            parts.append(
                {
                    "type": "reply",
                    "message_id": str(getattr(component, "id", "")),
                    "sender_name": str(getattr(component, "sender_nickname", "") or ""),
                    "text": str(getattr(component, "message_str", "") or ""),
                }
            )
        else:
            parts.append({"type": "plain", "text": f"[{type_name}]"})
    return parts


def parts_to_text(parts: Any) -> str:
    """Render persisted parts (list of dicts) into one context line body."""
    if not isinstance(parts, list):
        return ""
    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        part_type = str(part.get("type", "")).lower()
        if part_type == "plain":
            chunks.append(str(part.get("text", "")))
        elif part_type == "image":
            chunks.append("[Image]")
        elif part_type == "record":
            chunks.append("[Voice]")
        elif part_type == "video":
            chunks.append("[Video]")
        elif part_type == "file":
            chunks.append(f"[File: {part.get('filename') or 'file'}]")
        elif part_type == "at":
            chunks.append(f"@{part.get('name') or part.get('user_id') or ''}")
        elif part_type == "reply":
            sender = str(part.get("sender_name", "") or "")
            quoted = str(part.get("text", "") or "")
            detail = ": ".join(v for v in (sender, quoted) if v)
            chunks.append(f"[Reply: {detail}]" if detail else "[Reply]")
        else:
            fallback = str(part.get("text") or part.get("title") or "")
            if fallback:
                chunks.append(fallback)
    return " ".join(p for p in chunks if p).strip()


def describe_chain(chain: list[Any] | None) -> str:
    """Compact bracketed description used for quoted replies."""
    desc: list[str] = []
    for component in chain or []:
        if isinstance(component, Plain) and getattr(component, "text", None):
            desc.append(component.text)
        elif isinstance(component, Image):
            desc.append("[Image]")
        elif isinstance(component, At):
            desc.append(
                f"[At: {getattr(component, 'name', '') or getattr(component, 'qq', '')}]"
            )
        elif isinstance(component, Record):
            desc.append("[Voice]")
        elif isinstance(component, Video):
            desc.append("[Video]")
        elif isinstance(component, File):
            desc.append(f"[File: {getattr(component, 'name', '') or ''}]")
        elif isinstance(component, Forward):
            desc.append("[Forward]")
        elif isinstance(component, AtAll):
            desc.append("[At: All]")
        elif isinstance(component, Face):
            desc.append(f"[Sticker: {getattr(component, 'id', '')}]")
        elif isinstance(component, Reply):
            desc.append("[Quote]")
        else:
            desc.append(f"[{component.__class__.__name__}]")
    return "".join(desc) or "[Unknown]"


def render_chain(chain: list[Any] | None) -> str:
    """Render message components into one text body (history / review style)."""
    return parts_to_text(chain_to_parts(chain))


def render_history_row(record: Any) -> str:
    """Render one stored history record as a single context line (``#id [who]: text``)."""
    content = getattr(record, "content", None)
    role = "用户"
    parts = content
    if isinstance(content, dict):
        role = str(content.get("type", "user"))
        parts = content.get("message")
    text = parts_to_text(parts)
    sender = (
        getattr(record, "sender_name", None) or getattr(record, "sender_id", None) or ""
    )
    if str(role).lower() == "bot":
        sender = sender or "机器人"
    created_at = getattr(record, "created_at", None)
    stamp = ""
    if hasattr(created_at, "strftime"):
        try:
            dt = created_at
            if getattr(dt, "tzinfo", None) is None:
                dt = dt.replace(tzinfo=UTC)
            stamp = dt.astimezone().strftime("%H:%M:%S")
        except Exception:
            stamp = created_at.strftime("%H:%M:%S")
    who = f"{sender}/{stamp}" if sender and stamp else (sender or stamp)
    head = (
        f"#{getattr(record, 'id', '?')} [{who}]:"
        if who
        else f"#{getattr(record, 'id', '?')}:"
    )
    line = f"{head} {text}".rstrip()
    if len(line) > 300:
        line = line[:299] + "…"
    return line
