"""Import NewHuman under its production namespace ``astrbot.core.newhuman``.

* When the host dependencies are installed (CI), the real package is used.
* In a lightweight environment without the host's third-party deps,
  ``astrbot.core`` is replaced by a bare package pointing at the real
  directory, so the tests still exercise the production module names
  (``astrbot.core.newhuman``) without importing the host itself.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


class _NoopEngine:
    async def dispose(self) -> None:
        return None


class _NoopDbHelper:
    engine = _NoopEngine()


def _stub_core() -> None:
    # Drop any partially imported host modules left by the failed import.
    for name in [
        n for n in sys.modules if n == "astrbot.core" or n.startswith("astrbot.core.")
    ]:
        sys.modules.pop(name, None)
    core = types.ModuleType("astrbot.core")
    core.__path__ = [str(_ROOT / "astrbot" / "core")]
    core.__package__ = "astrbot.core"
    # The repository-root tests/conftest.py disposes core.db_helper at session end.
    core.db_helper = _NoopDbHelper()  # type: ignore[attr-defined]
    sys.modules["astrbot.core"] = core


try:  # pragma: no cover - depends on the installed host dependencies
    import astrbot.core.newhuman  # noqa: F401
except Exception:
    _stub_core()
