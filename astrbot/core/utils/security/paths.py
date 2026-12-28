"""Path containment helpers for user-supplied backup/archive names."""

from __future__ import annotations

import os
from pathlib import Path


class PathBoundaryError(ValueError):
    """A path would escape the directory that owns it."""


def validate_leaf_name(name: object) -> str:
    """Validate a single file name (no separators, NUL, dot segments)."""
    text = str(name or "")
    if (
        not text
        or text in {".", ".."}
        or "/" in text
        or "\\" in text
        or "\x00" in text
        or os.path.basename(text) != text
    ):
        raise PathBoundaryError("invalid leaf filename")
    return text


def resolve_within(
    base: str | os.PathLike[str], *parts: str | os.PathLike[str]
) -> Path:
    """Resolve ``parts`` under ``base`` and reject escapes/symlink traversal."""
    base_path = Path(base).resolve(strict=False)
    candidate = base_path.joinpath(*parts).resolve(strict=False)
    if candidate == base_path or not candidate.is_relative_to(base_path):
        raise PathBoundaryError("target path escapes base directory")
    return candidate


def is_path_within(
    target: str | os.PathLike[str],
    base: str | os.PathLike[str],
    *,
    allow_equal: bool = True,
) -> bool:
    """Return whether ``target`` resolves inside ``base`` (symlink-safe)."""
    base_path = Path(base).resolve(strict=False)
    target_path = Path(target).resolve(strict=False)
    if not allow_equal and target_path == base_path:
        return False
    return target_path.is_relative_to(base_path)
