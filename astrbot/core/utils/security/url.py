"""Public-URL validation shared by dashboard/provider/plugin surfaces."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

LOCAL_HOSTNAMES = {"localhost", "metadata.google.internal"}
DEFAULT_SCHEMES = ("http", "https")

class UnsafeURLError(ValueError):
    """A URL failed validation; ``reason`` allows callers to localize text."""

    def __init__(self, reason: str, *, label: str = "URL") -> None:
        super().__init__(f"unsafe {label}: {reason}")
        self.reason = reason
        self.label = label

def _normalize_host(raw: str) -> str:
    return raw.lower().strip("[]").rstrip(".")

def ensure_public_host(
    host: str, *, label: str = "URL", allow_unresolved: bool = False
) -> None:
    """Reject local/private hosts, resolving DNS names to all addresses."""
    normalized = _normalize_host(host)
    if not normalized:
        raise UnsafeURLError("invalid", label=label)
    if normalized in LOCAL_HOSTNAMES or normalized.endswith(".localhost"):
        raise UnsafeURLError("local", label=label)
    try:
        addresses = [ipaddress.ip_address(normalized)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(normalized, None)
        except OSError as exc:
            if allow_unresolved:
                return
            raise UnsafeURLError("resolve_failed", label=label) from exc
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
        if not addresses:
            raise UnsafeURLError("resolve_failed", label=label)
    if any(not address.is_global for address in addresses):
        raise UnsafeURLError("non_public", label=label)

def validate_public_url(
    value: object,
    *,
    label: str = "URL",
    schemes: tuple[str, ...] = DEFAULT_SCHEMES,
    strip_trailing_slash: bool = False,
    allow_unresolved: bool = False,
) -> str:
    """Validate and normalize an absolute public URL."""
    text = str(value or "").strip()
    if strip_trailing_slash:
        text = text.rstrip("/")
    if not text:
        raise UnsafeURLError("required", label=label)
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in schemes or not parsed.hostname:
        raise UnsafeURLError("invalid", label=label)
    ensure_public_host(
        parsed.hostname, label=label, allow_unresolved=allow_unresolved
    )
    return text
