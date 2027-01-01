"""Dynamic persona backend factory (AstraHumanity).

This module owns the wiring that used to live in ``core_lifecycle``: choosing
the SQLite store for ``nh_*`` tables and registering the persona response
guard.  The host core only passes the shared database handle and config
manager, just like for any other persona backend.
"""

from __future__ import annotations

from typing import Any

from .manager import NewPersonaManager
from .sqlite_store import SQLitePersonaStore, default_data_v4_path


def build_newhuman_persona_manager(*, db_helper: Any, acm: Any) -> NewPersonaManager:
    """Build the dynamic persona manager backed by the shared SQLite file."""
    db_path = getattr(db_helper, "db_path", None) or default_data_v4_path()
    manager = NewPersonaManager(
        store=SQLitePersonaStore(db_path),
        acm=acm,
        db_helper=db_helper,
    )
    # The response post-processor is an optional extension of this backend:
    # only an active dynamic persona manager registers it with the agent runtime.
    from .response_guard import (
        register_persona_response_guard,
        register_simulation_response_guard,
    )

    # Extraction runs before the reviewer: the gate judges the extracted line.
    register_simulation_response_guard()
    register_persona_response_guard()
    return manager
