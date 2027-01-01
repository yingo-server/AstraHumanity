"""Regression tests for MCP config copying (defect #35).

``FunctionToolManager.load_mcp_config`` used to hand back the module-level
``DEFAULT_MCP_CONFIG`` singleton whenever ``mcp_server.json`` was missing or
unparseable.  Callers (``ToolsService.add_mcp_server`` & friends) mutate the
returned object in place (``config["mcpServers"][name] = ...``) and write it
straight back, so a single corrupt JSON file turned "add one server" into
"replace the whole file with an empty baseline" while also poisoning the
in-process constant.

These tests pin the contract:

* every return path yields objects that share no mutable state with
  ``DEFAULT_MCP_CONFIG`` (or with each other);
* a corrupt config file never silently degrades into the shared default and
  is never overwritten with an empty baseline;
* the helpers that prepare/save configs do not mutate the caller's object.
"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot.core.provider import func_tool_manager as ftm
from astrbot.core.provider.func_tool_manager import (
    DEFAULT_MCP_CONFIG,
    FunctionToolManager,
    _prepare_config,
)
from astrbot.dashboard.services.tools_service import ToolsService, ToolsServiceError

# ── helpers ──────────────────────────────────────────────────────────


@pytest.fixture
def manager(tmp_path, monkeypatch) -> FunctionToolManager:
    """A manager whose mcp_server.json lives in an isolated temp directory."""
    monkeypatch.setattr(ftm, "get_astrbot_data_path", lambda: str(tmp_path))
    return FunctionToolManager()


@pytest.fixture
def config_path(tmp_path):
    return tmp_path / "mcp_server.json"


def _assert_default_intact() -> None:
    assert DEFAULT_MCP_CONFIG == {"mcpServers": {}}
    assert DEFAULT_MCP_CONFIG["mcpServers"] == {}
    assert isinstance(DEFAULT_MCP_CONFIG["mcpServers"], dict)


def _make_service(manager: FunctionToolManager) -> ToolsService:
    return ToolsService(
        SimpleNamespace(
            provider_manager=SimpleNamespace(llm_tools=manager),
        )
    )


# ── load_mcp_config: missing file ────────────────────────────────────


def test_missing_file_returns_private_deepcopy_of_default(manager, config_path):
    result = manager.load_mcp_config()

    assert result == {"mcpServers": {}}
    assert result is not DEFAULT_MCP_CONFIG
    assert result["mcpServers"] is not DEFAULT_MCP_CONFIG["mcpServers"]

    # A default file was created on disk, and it is a normal, writable file.
    assert config_path.is_file()
    assert json.loads(config_path.read_text(encoding="utf-8")) == {"mcpServers": {}}

    # Mutating the result must not leak into the shared constant.
    result["mcpServers"]["weather"] = {"url": "https://example.com/mcp"}
    result["mcpServers"]["weather"]["transport"] = "sse"
    result["injected"] = True

    _assert_default_intact()
    assert list(DEFAULT_MCP_CONFIG) == ["mcpServers"]


def test_two_loads_never_share_state(manager):
    first = manager.load_mcp_config()
    second = manager.load_mcp_config()

    assert first is not second
    assert first["mcpServers"] is not second["mcpServers"]

    first["mcpServers"]["alpha"] = {"url": "https://example.com/alpha"}
    assert second == {"mcpServers": {}}
    _assert_default_intact()


# ── load_mcp_config: corrupt / invalid JSON ──────────────────────────


def test_corrupt_json_raises_instead_of_returning_shared_default(manager, config_path):
    broken = '{"mcpServers": {"existing": {"url": "https://example.com"'
    config_path.write_text(broken, encoding="utf-8")

    with pytest.raises(ValueError):
        manager.load_mcp_config()

    # The shared constant was neither handed out nor modified.
    _assert_default_intact()

    # The broken file is left untouched so the operator can repair it: it must
    # not be overwritten with an empty baseline.
    assert config_path.read_text(encoding="utf-8") == broken


@pytest.mark.parametrize("payload", ["[]", '"just a string"', "42", "null", "[1, 2]"])
def test_non_object_root_raises_and_keeps_default_intact(manager, config_path, payload):
    config_path.write_text(payload, encoding="utf-8")

    with pytest.raises(ValueError):
        manager.load_mcp_config()

    _assert_default_intact()
    assert config_path.read_text(encoding="utf-8") == payload


def test_empty_file_raises_and_keeps_default_intact(manager, config_path):
    config_path.write_text("", encoding="utf-8")

    with pytest.raises(ValueError):
        manager.load_mcp_config()

    _assert_default_intact()


# ── end-to-end: defect #35 scenario through ToolsService ─────────────


@pytest.mark.asyncio
async def test_add_server_after_corrupt_config_does_not_wipe_existing_servers(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(ftm, "get_astrbot_data_path", lambda: str(tmp_path))
    manager = FunctionToolManager()
    service = _make_service(manager)

    config_path = tmp_path / "mcp_server.json"
    existing = {
        "mcpServers": {
            "alpha": {
                "url": "https://example.com/alpha",
                "transport": "sse",
                "active": True,
            }
        }
    }
    config_path.write_text(json.dumps(existing), encoding="utf-8")

    # Corrupt the file: previously this made add_mcp_server start from the
    # shared empty default and overwrite every existing server.
    broken = '{"mcpServers": {"alpha": {"url": '
    config_path.write_text(broken, encoding="utf-8")

    with pytest.raises(ToolsServiceError):
        await service.add_mcp_server(
            {
                "name": "beta",
                "url": "https://example.com/beta",
                "transport": "sse",
            }
        )

    assert config_path.read_text(encoding="utf-8") == broken
    _assert_default_intact()

    # Once the file is repaired, existing servers are still there and a new
    # server is added on top of them rather than replacing them.
    config_path.write_text(json.dumps(existing), encoding="utf-8")
    monkeypatch.setattr(
        manager, "test_mcp_server_connection", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(manager, "enable_mcp_server", AsyncMock(return_value=None))

    message = await service.add_mcp_server(
        {"name": "beta", "url": "https://example.com/beta", "transport": "sse"}
    )

    assert message == "Successfully added MCP server beta"
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert set(saved["mcpServers"]) == {"alpha", "beta"}
    assert saved["mcpServers"]["alpha"] == existing["mcpServers"]["alpha"]
    _assert_default_intact()


# ── _prepare_config / _quick_test_mcp_connection ─────────────────────


def test_prepare_config_does_not_mutate_nested_caller_config():
    nested = {
        "mcpServers": {
            "srv": {
                "url": "https://example.com/mcp",
                "transport": "sse",
                "active": True,
            }
        }
    }
    snapshot = copy.deepcopy(nested)

    prepared = _prepare_config(nested)

    assert prepared["url"] == "https://example.com/mcp"
    assert "active" not in prepared
    # The caller's nested dict is intact and not aliased by the result.
    assert nested == snapshot
    assert prepared is not nested["mcpServers"]["srv"]


def test_prepare_config_does_not_mutate_flat_caller_config():
    flat = {"url": "https://example.com/mcp", "transport": "sse", "active": True}
    snapshot = copy.deepcopy(flat)

    prepared = _prepare_config(flat)

    assert "active" not in prepared
    assert flat == snapshot
    assert prepared is not flat


@pytest.mark.asyncio
async def test_quick_test_connection_keeps_caller_config_intact(monkeypatch):
    class FakeResponse:
        status = 200
        reason = "OK"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, *_args, **_kwargs):
            return FakeResponse()

        def post(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr(ftm.aiohttp, "ClientSession", lambda *a, **kw: FakeSession())

    nested = {
        "mcpServers": {
            "srv": {
                "url": "https://example.com/mcp",
                "transport": "sse",
                "active": True,
            }
        }
    }
    snapshot = copy.deepcopy(nested)

    ok, error = await ftm._quick_test_mcp_connection(nested)

    assert ok is True
    assert error == ""
    assert nested == snapshot
    assert nested["mcpServers"]["srv"]["active"] is True


# ── save_mcp_config ──────────────────────────────────────────────────


def test_save_does_not_consume_or_mutate_caller_config(manager, config_path):
    payload = {
        "mcpServers": {
            "alpha": {
                "url": "https://example.com/alpha",
                "transport": "sse",
                "active": True,
            }
        }
    }
    snapshot = copy.deepcopy(payload)

    assert manager.save_mcp_config(payload) is True
    assert payload == snapshot
    assert json.loads(config_path.read_text(encoding="utf-8")) == snapshot


def test_saving_the_shared_default_is_harmless(manager, config_path):
    assert manager.save_mcp_config(DEFAULT_MCP_CONFIG) is True

    assert json.loads(config_path.read_text(encoding="utf-8")) == {"mcpServers": {}}
    _assert_default_intact()


def test_save_failure_returns_false(manager, config_path):
    # A directory in place of the config file makes the atomic replace fail.
    config_path.mkdir()

    assert manager.save_mcp_config({"mcpServers": {}}) is False
    _assert_default_intact()
