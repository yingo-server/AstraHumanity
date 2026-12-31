"""Static architecture boundaries for the dynamic persona backend."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST_ALLOWED_IMPORTERS = {
    # Only the backend factory may lazily import the selected backend.
    ROOT / "astrbot" / "core" / "persona_backends.py",
    # Thin compatibility module that delegates to the host-level brand.
    ROOT / "astrbot" / "core" / "newhuman" / "brand.py",
}


def _imports_newhuman_internals(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(
                alias.name.startswith("astrbot.core.newhuman") for alias in node.names
            ):
                return True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.startswith("astrbot.core.newhuman"):
                return True
    return False


def test_host_does_not_import_dynamic_persona_internals() -> None:
    violations = []
    for path in (ROOT / "astrbot").rglob("*.py"):
        if "newhuman" in path.parts:
            continue
        if path in HOST_ALLOWED_IMPORTERS:
            continue
        if _imports_newhuman_internals(path):
            violations.append(str(path.relative_to(ROOT)))
    assert violations == []


def test_host_level_modules_exist() -> None:
    for rel in (
        "astrbot/core/brand.py",
        "astrbot/core/persona_contract.py",
        "astrbot/core/persona_defaults.py",
        "astrbot/core/persona_backends.py",
        "astrbot/core/astr_agent_runtime/response_guard.py",
    ):
        assert (ROOT / rel).is_file(), rel
