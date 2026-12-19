"""Make ``newhuman`` importable without importing the heavy ``astrbot`` package."""

from __future__ import annotations

import sys
from pathlib import Path

_CORE_DIR = Path(__file__).resolve().parents[2] / "astrbot" / "core"
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))
