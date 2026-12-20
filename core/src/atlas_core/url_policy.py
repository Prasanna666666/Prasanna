"""The one URL check the browser and the sign-in code share: scheme and exact host only."""

from __future__ import annotations

from urllib.parse import urlsplit


def allowed(url: str, hosts: frozenset[str], schemes: frozenset[str]) -> bool:
    parts = urlsplit(url)
    return parts.scheme in schemes and (parts.hostname or "") in hosts
