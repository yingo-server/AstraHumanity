"""Tests for /version, /status and hardened /help built-in commands."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.builtin_stars.builtin_commands.commands.meta import MetaCommands
from astrbot.core import brand


class _FakeProvider:
    def meta(self):
        return SimpleNamespace(id="prov-1", model="demo-model")


class _FakePlatform:
    def meta(self):
        return SimpleNamespace(name="qq_official")


class _FakeEvent:
    def __init__(self, platform: str = "qq_official", group: str = "g-1") -> None:
        self.unified_msg_origin = "qq_official:GroupMessage:g-1"
        self._platform = platform
        self._group = group
        self.result = None

    def get_platform_name(self):
        return self._platform

    def get_group_id(self):
        return self._group

    def set_result(self, result):
        self.result = result


def _context():
    return SimpleNamespace(
        async_get_locale=None,
        get_locale=_async_return("zh-CN"),
        platform_manager=SimpleNamespace(platform_insts=[_FakePlatform()]),
        provider_manager=SimpleNamespace(provider_insts=[object(), object()]),
        get_using_provider=lambda umo=None: _FakeProvider(),
        persona_manager=SimpleNamespace(backend_name="newhuman"),
    )


def _async_return(value):
    async def _inner(*args, **kwargs):
        return value

    return _inner


@pytest.mark.asyncio
async def test_version_includes_service_copyright_and_license(monkeypatch):
    import astrbot.builtin_stars.builtin_commands.commands.meta as meta_module

    async def fake_dashboard_version():
        return "1.2.3"

    monkeypatch.setattr(meta_module, "get_dashboard_version", fake_dashboard_version)

    event = _FakeEvent()
    await MetaCommands(_context()).version(event)

    text = event.result.get_plain_text()
    assert brand.NAME in text
    assert brand.LICENSE in text
    assert "1.2.3" in text
    assert "All rights reserved" in text
    assert "Copyright ©" in text
    assert "License:" in text
    assert "Upstream:" in text


@pytest.mark.asyncio
async def test_status_reports_platforms_providers_and_persona(monkeypatch):
    import astrbot.builtin_stars.builtin_commands.commands.meta as meta_module

    async def fake_dashboard_version():
        return "1.2.3"

    monkeypatch.setattr(meta_module, "get_dashboard_version", fake_dashboard_version)

    event = _FakeEvent()
    await MetaCommands(_context()).status(event)

    text = event.result.get_plain_text()
    assert "平台" in text
    assert "qq_official" in text
    assert "prov-1" in text
    assert "newhuman" in text
    assert brand.LICENSE in text
