"""Identity layer tests: one canonical UMO parser, no ad-hoc slicing."""

from __future__ import annotations

from pathlib import Path

from astrbot.core.platform.message_session import (
    MessageSession,
    platform_id_of,
    split_umo,
    umo_belongs_to_platform,
)
from astrbot.core.platform.message_type import MessageType

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_split_umo_basic():
    assert split_umo("aiocqhttp:GroupMessage:g1") == (
        "aiocqhttp",
        "GroupMessage",
        "g1",
    )


def test_split_umo_keeps_colons_in_session_id():
    assert split_umo("telegram:FriendMessage:chat:42") == (
        "telegram",
        "FriendMessage",
        "chat:42",
    )


def test_split_umo_rejects_malformed():
    assert split_umo(None) is None
    assert split_umo("") is None
    assert split_umo("no-colon") is None
    assert split_umo("only:two") is None
    assert split_umo(":GroupMessage:g1") is None


def test_platform_id_of():
    assert platform_id_of("aiocqhttp:GroupMessage:g1") == "aiocqhttp"
    assert platform_id_of("telegram:FriendMessage:chat:42") == "telegram"
    assert platform_id_of("") == ""
    assert platform_id_of(None) == ""
    # Malformed input still yields the first segment rather than raising.
    assert platform_id_of("no-colon") == "no-colon"


def test_umo_belongs_to_platform():
    assert umo_belongs_to_platform("aiocqhttp:GroupMessage:g1", "aiocqhttp")
    assert not umo_belongs_to_platform("telegram:GroupMessage:g1", "aiocqhttp")
    assert not umo_belongs_to_platform("aiocqhttp:GroupMessage:g1", "")
    assert not umo_belongs_to_platform(None, "aiocqhttp")


def test_message_session_from_str_uses_split_umo():
    session = MessageSession.from_str("aiocqhttp:GroupMessage:g1")
    assert session.platform_id == "aiocqhttp"
    assert session.message_type is MessageType.GROUP_MESSAGE
    assert session.session_id == "g1"
    assert str(session) == "aiocqhttp:GroupMessage:g1"


def test_message_session_from_str_rejects_malformed():
    try:
        MessageSession.from_str("broken")
    except ValueError:
        pass
    else:  # pragma: no cover - the assertion below is the real check
        raise AssertionError("malformed UMO must raise ValueError")


def test_no_ad_hoc_umo_parsing_in_source():
    """The UMO string is parsed in exactly one module: message_session.py."""
    offenders: list[str] = []
    source_root = REPO_ROOT / "astrbot"
    for path in source_root.rglob("*.py"):
        if path.name == "message_session.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if 'partition(":")[0]' in line or "partition(':')[0]" in line:
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{lineno}")
    assert offenders == []
