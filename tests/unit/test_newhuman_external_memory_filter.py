"""Native governance for externally injected long-term memory blocks."""

from types import SimpleNamespace

from astrbot.core.astr_agent_runtime.main_agent.builder import (
    _external_memory_enabled,
    _strip_external_memory_parts,
)


def test_strip_external_memory_parts_keeps_other_parts():
    memory_part = SimpleNamespace(text="【长期记忆】\n性格：高冷")
    other = SimpleNamespace(text="[Image Caption] 一张狐狸头标志")
    req = SimpleNamespace(extra_user_content_parts=[memory_part, other])
    _strip_external_memory_parts(req)
    assert req.extra_user_content_parts == [other]


def test_external_memory_flag_defaults_enabled_and_can_be_disabled():
    class Ctx:
        def __init__(self, cfg):
            self.cfg = cfg

        def get_config(self, umo=None):
            return self.cfg

    event = SimpleNamespace(unified_msg_origin="webchat:FriendMessage:x")
    assert _external_memory_enabled(Ctx({}), event) is True
    assert (
        _external_memory_enabled(
            Ctx({"newhuman": {"memory": {"external_enabled": False}}}), event
        )
        is False
    )
