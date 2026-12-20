"""Logger factory for the dynamic persona layer.

Uses AstrBot's LogManager when the host is available so records carry the
fields its formatter expects (``plugin_tag`` etc.); falls back to a plain
stdlib logger when the package is imported standalone (tests, tools).
"""

from __future__ import annotations

import logging


def get_logger(name: str) -> logging.Logger:
    try:
        from astrbot.core.log import LogManager

        return LogManager.GetLogger(name)
    except Exception:
        return logging.getLogger(name)
