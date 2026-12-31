"""External long-term memory is never allowed into the main context."""

from types import SimpleNamespace

from astrbot.core.astr_agent_runtime.main_agent.builder import (
    _strip_external_memory_parts,
)


def test_strip_external_memory_parts_keeps_other_parts():
    memory_part = SimpleNamespace(text="【长期记忆】\n性格：高冷")
    other = SimpleNamespace(text="[Image Caption] 一张狐狸头标志")
    req = SimpleNamespace(extra_user_content_parts=[memory_part, other])
    _strip_external_memory_parts(req)
    assert req.extra_user_content_parts == [other]


def test_strip_external_memory_parts_is_unconditional():
    parts = [
        SimpleNamespace(text="【长期记忆】第一块"),
        SimpleNamespace(text="普通用户内容"),
        SimpleNamespace(text="【长期记忆】第二块"),
    ]
    req = SimpleNamespace(extra_user_content_parts=list(parts))
    _strip_external_memory_parts(req)
    assert [p.text for p in req.extra_user_content_parts] == ["普通用户内容"]
