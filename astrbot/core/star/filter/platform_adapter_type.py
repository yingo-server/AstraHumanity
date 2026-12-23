import enum

from astrbot.core.config import AstrBotConfig
from astrbot.core.platform.astr_message_event import AstrMessageEvent

from . import HandlerFilter


class PlatformAdapterType(enum.Flag):
    AIOCQHTTP = 1 << 0
    QQOFFICIAL = 1 << 1
    QQOFFICIAL_WEBHOOK = 1 << 2
    TELEGRAM = 1 << 3
    WECOM = 1 << 4
    WECOM_AI_BOT = 1 << 5
    LARK = 1 << 6
    DINGTALK = 1 << 7
    DISCORD = 1 << 8
    SLACK = 1 << 9
    KOOK = 1 << 10
    VOCECHAT = 1 << 11
    WEIXIN_OFFICIAL_ACCOUNT = 1 << 12
    SATORI = 1 << 13
    MISSKEY = 1 << 14
    LINE = 1 << 15
    MATRIX = 1 << 16
    WEIXIN_OC = 1 << 17
    MATTERMOST = 1 << 18
    WEBCHAT = 1 << 19
    ALL = (1 << 20) - 1


ADAPTER_NAME_2_TYPE = {
    "aiocqhttp": PlatformAdapterType.AIOCQHTTP,
    "qq_official": PlatformAdapterType.QQOFFICIAL,
    "qq_official_webhook": PlatformAdapterType.QQOFFICIAL_WEBHOOK,
    "telegram": PlatformAdapterType.TELEGRAM,
    "wecom": PlatformAdapterType.WECOM,
    "wecom_ai_bot": PlatformAdapterType.WECOM_AI_BOT,
    "lark": PlatformAdapterType.LARK,
    "dingtalk": PlatformAdapterType.DINGTALK,
    "discord": PlatformAdapterType.DISCORD,
    "slack": PlatformAdapterType.SLACK,
    "kook": PlatformAdapterType.KOOK,
    "vocechat": PlatformAdapterType.VOCECHAT,
    "weixin_official_account": PlatformAdapterType.WEIXIN_OFFICIAL_ACCOUNT,
    "satori": PlatformAdapterType.SATORI,
    "misskey": PlatformAdapterType.MISSKEY,
    "line": PlatformAdapterType.LINE,
    "matrix": PlatformAdapterType.MATRIX,
    "weixin_oc": PlatformAdapterType.WEIXIN_OC,
    "mattermost": PlatformAdapterType.MATTERMOST,
    "webchat": PlatformAdapterType.WEBCHAT,
}


class PlatformAdapterTypeFilter(HandlerFilter):
    def __init__(self, platform_adapter_type_or_str: PlatformAdapterType | str) -> None:
        if isinstance(platform_adapter_type_or_str, str):
            self.platform_type = ADAPTER_NAME_2_TYPE.get(platform_adapter_type_or_str)
        else:
            self.platform_type = platform_adapter_type_or_str

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        if (
            self.platform_type is not None
            and (self.platform_type & PlatformAdapterType.ALL)
            == PlatformAdapterType.ALL
        ):
            return True

        adapter_name = event.get_platform_name()
        if adapter_name in ADAPTER_NAME_2_TYPE and self.platform_type is not None:
            return bool(ADAPTER_NAME_2_TYPE[adapter_name] & self.platform_type)
        return False
