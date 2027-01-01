from dataclasses import dataclass, field

from astrbot.core.platform.message_type import MessageType


@dataclass
class MessageSession:
    """描述一条消息在 AstrBot 中对应的会话的唯一标识。
    如果您需要实例化 MessageSession，请不要给 platform_id 赋值（或者同时给 platform_name 和 platform_id 赋值相同值）。它会在 __post_init__ 中自动设置为 platform_name 的值。
    """

    platform_name: str
    """平台适配器实例的唯一标识符。自 AstrBot v4.0.0 起，该字段实际为 platform_id。"""
    message_type: MessageType
    session_id: str
    platform_id: str = field(init=False)

    def __str__(self) -> str:
        return f"{self.platform_id}:{self.message_type.value}:{self.session_id}"

    def __post_init__(self):
        self.platform_id = self.platform_name

    @staticmethod
    def from_str(session_str: str):
        parts = split_umo(session_str)
        if parts is None:
            raise ValueError(f"invalid unified_msg_origin: {session_str!r}")
        platform_id, message_type, session_id = parts
        return MessageSession(platform_id, MessageType(message_type), session_id)


def split_umo(umo: str | None) -> tuple[str, str, str] | None:
    """Split a UMO into ``(platform_id, message_type, session_id)``.

    Tolerant: returns ``None`` for empty or malformed input (fewer than three
    colon-separated parts, or an empty platform id). The session id itself
    may contain colons.

    This is the *only* place that parses the UMO string; callers above must
    use it (or :func:`platform_id_of`) instead of slicing the string themselves.
    """
    if not umo:
        return None
    parts = str(umo).split(":", 2)
    if len(parts) != 3:
        return None
    platform_id, message_type, session_id = parts
    if not platform_id:
        return None
    return platform_id, message_type, session_id


def platform_id_of(umo: str | None) -> str:
    """Platform adapter instance ID encoded in a UMO ("" when absent)."""
    if not umo:
        return ""
    return str(umo).split(":", 1)[0]


def umo_belongs_to_platform(umo: str | None, platform_id: str) -> bool:
    """Whether ``umo`` is addressed to the given platform adapter instance."""
    return bool(platform_id) and platform_id_of(umo) == platform_id


MessageSesion = MessageSession  # back compatibility
