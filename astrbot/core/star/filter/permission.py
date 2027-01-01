import enum

from astrbot.core.config import AstrBotConfig
from astrbot.core.platform.astr_message_event import AstrMessageEvent

from . import HandlerFilter


class PermissionType(enum.Flag):
    """Command permissions; MEMBER also allows administrators."""

    ADMIN = enum.auto()
    MEMBER = enum.auto()
    GROUP_ADMIN = enum.auto()
    SHARED_GROUP_ADMIN = enum.auto()


COMMAND_PERMISSION_TYPES = {
    "admin": PermissionType.ADMIN,
    "member": PermissionType.MEMBER,
    "group_admin": PermissionType.GROUP_ADMIN,
    "shared_group_admin": PermissionType.SHARED_GROUP_ADMIN,
}


class PermissionTypeFilter(HandlerFilter):
    def __init__(
        self, permission_type: PermissionType, raise_error: bool = True
    ) -> None:
        self.permission_type = permission_type
        self.raise_error = raise_error

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """Check the sender's permission in the current chat.

        Args:
            event: Incoming command event.
            cfg: Active AstrBot configuration.

        Returns:
            Whether the sender may run the command.
        """
        perm = self.permission_type
        group_id = event.get_group_id()
        if perm & PermissionType.ADMIN:
            return event.is_admin()
        if perm & PermissionType.MEMBER:
            return True
        if perm & PermissionType.GROUP_ADMIN:
            # Fail closed: group-admin permissions need a group context, so a
            # private chat (no group_id) is denied instead of falling through.
            if not group_id:
                return False
            return event.is_admin()
        if perm & PermissionType.SHARED_GROUP_ADMIN:
            # The pipeline marks actual isolation, including platform support.
            if not group_id:
                # Private chat: nobody is a group admin there, so only global
                # admins qualify (fail closed for ordinary users).
                return event.is_admin()
            return event.is_admin() or bool(event.get_extra("_session_isolated", False))
        # Unknown/empty permission mask: deny rather than silently allow.
        return False
