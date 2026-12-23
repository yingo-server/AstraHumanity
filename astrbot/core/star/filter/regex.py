import re

from astrbot.core.config import AstrBotConfig
from astrbot.core.platform.astr_message_event import AstrMessageEvent

from . import HandlerFilter


# 正则表达式过滤器不会受到 wake_prefix 的制约。
class RegexFilter(HandlerFilter):
    """正则表达式过滤器"""

    def __init__(self, regex: str | re.Pattern, ignore_prefix: bool = False) -> None:
        self.regex = re.compile(regex)
        self.regex_str = self.regex.pattern
        self.ignore_prefix = ignore_prefix

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        if not self.ignore_prefix and not event.is_at_or_wake_command:
            return False
        return bool(self.regex.search(event.get_message_str().strip()))
