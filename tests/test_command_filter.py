from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.star.filter.command import CommandFilter, GreedyStr


async def postponed_annotations_handler(
    self,
    event,
    machine: str,
    retries: int = 1,
) -> None:
    pass


def test_command_filter_resolves_postponed_annotations():
    command_filter = CommandFilter(
        "probe",
        handler_md=SimpleNamespace(handler=postponed_annotations_handler),
    )

    assert command_filter.handler_params == {"machine": str, "retries": 1}
    assert command_filter.validate_and_convert_params(
        ["server-1", "2"],
        command_filter.handler_params,
    ) == {"machine": "server-1", "retries": 2}


def test_command_filter_rejects_missing_postponed_required_param():
    command_filter = CommandFilter(
        "probe",
        handler_md=SimpleNamespace(handler=postponed_annotations_handler),
    )

    with pytest.raises(ValueError, match="必要参数缺失"):
        command_filter.validate_and_convert_params([], command_filter.handler_params)


class _FakeEvent:
    def __init__(self, text: str) -> None:
        self._text = text
        self.is_at_or_wake_command = True
        self.extras: dict = {}

    def get_message_str(self) -> str:
        return self._text

    def set_extra(self, key: str, value) -> None:
        self.extras[key] = value


def test_filter_preserves_greedy_whitespace():
    def handler(self, event, body: GreedyStr):
        pass

    cmd_filter = CommandFilter(
        "echo",
        handler_md=SimpleNamespace(handler=handler),
    )
    assert cmd_filter.handler_params.get("body") is GreedyStr

    event = _FakeEvent("echo line1\n    indented line2\n  line3")
    cfg = {}
    assert cmd_filter.filter(event, cfg) is True
    assert event.extras["parsed_params"]["body"] == "line1\n    indented line2\n  line3"


def test_longest_alias_wins():
    def handler(self, event, rest: str = ""):
        pass

    cmd_filter = CommandFilter(
        "help",
        alias={"help all"},
        handler_md=SimpleNamespace(handler=handler),
    )
    event = _FakeEvent("help all")
    assert cmd_filter.filter(event, {}) is True
    assert event.extras["parsed_params"].get("rest") == ""
