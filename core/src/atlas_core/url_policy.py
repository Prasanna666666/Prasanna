"""The one URL check the browser and the sign-in code share: scheme, exact host, port and, when given, allowed path prefixes.

https is held to port 443 unless another port is named. http (local test pages only) is held to a port only when one is named.
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import unquote, urlsplit

HTTPS_PORT = 443


def allowed(url: str, hosts: frozenset[str], schemes: frozenset[str], port: int | None = None, paths: Iterable[str] | None = None) -> bool:
    """Return whether a URL is allowed by its scheme, host, port and optional path rules."""
    try:
        parts = urlsplit(url)
        actual = parts.port
    except ValueError:
        return False
    if parts.scheme not in schemes or (parts.hostname or "") not in hosts or parts.username is not None or parts.password is not None:
        return False
    if port is not None:
        if (actual if actual is not None else {"https": HTTPS_PORT, "http": 80}.get(parts.scheme)) != port:
            return False
    elif parts.scheme == "https" and actual not in (None, HTTPS_PORT):
        return False
    return paths is None or _path_allowed(parts.path or "/", paths)


def _path_allowed(path: str, prefixes: Iterable[str]) -> bool:
    """A path under an allowed prefix. A path that a server could read as another one (dot segments, encoded separators) is refused."""
    decoded = unquote(path)
    if "\\" in decoded or "%2f" in path.lower() or "%" in decoded or any(part in (".", "..") for part in decoded.split("/")):
        return False
    return any(path == p or path.startswith(p.rstrip("/") + "/") or p == "/" for p in prefixes)
