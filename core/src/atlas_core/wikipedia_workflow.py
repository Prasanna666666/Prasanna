"""A single typed public read: no arbitrary selectors, browser cookies, form writes, or remote instructions."""

from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from urllib.parse import quote

from .actions import ActionGateway
from .errors import CoreError

HOST = "en.wikipedia.org"
KEY = re.compile(r"[0-9a-f]{32}")
_LIMIT = 128
_LIFETIME = 120
_QUERY_LIMIT = 240


@dataclass
class _Read:
    expires: float
    stopped: bool = False


class WikipediaWorkflow:
    """Owner-started Wikipedia reading workflow: builds addresses from keys and records actions via the gateway."""

    def __init__(self, gateway: ActionGateway, *, clock: Callable[[], float] = monotonic) -> None:
        self._gateway, self._clock = gateway, clock
        self._pending: dict[tuple[str, str], _Read] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        self._pending = {key: state for key, state in self._pending.items() if state.expires > now}

    def stop(self, owner: str, key: str) -> dict[str, bool]:
        """Stop a Wikipedia workflow by its key, after checking that the key is well formed."""
        if not KEY.fullmatch(key):
            raise CoreError("invalid_request")
        with self._lock:
            now = self._clock()
            self._prune(now)
            existing = self._pending.get((owner, key))
            if existing is None and len(self._pending) >= _LIMIT:
                raise CoreError("conflict")
            self._pending[(owner, key)] = _Read(now + _LIFETIME, stopped=True)
        return {"stopped": True}

    def start(
        self,
        owner: str,
        key: str,
        query: str,
        read: Callable[[str, Callable[[], bool]], dict[str, object]],
        authorized: Callable[[], bool],
    ) -> tuple[dict[str, object], Callable[[], bool]]:
        """Start a Wikipedia workflow for the owner from a key and query, if the authorisation still holds."""
        url = _address(key, query)
        if not authorized():
            raise CoreError("forbidden")
        identity = owner, key
        with self._lock:
            now = self._clock()
            self._prune(now)
            if identity in self._pending or len(self._pending) >= _LIMIT:
                raise CoreError("conflict")
            state = _Read(now + _LIFETIME)
            self._pending[identity] = state

        def current() -> bool:
            with self._lock:
                live = self._pending.get(identity) is state and not state.stopped and self._clock() < state.expires
            return live and authorized()

        fingerprint = hashlib.sha256(key.encode("ascii")).hexdigest()
        self._gateway.log_public_lookup(fingerprint, "started")
        try:
            if not current():
                raise CoreError("forbidden")
            result = read(url, current)
            if not current():
                raise CoreError("forbidden")
            if result.get("domain") != HOST or result.get("trust") != "untrusted" or result.get("authority") != "none":
                raise CoreError("internal_error")
        except Exception:
            self._gateway.log_public_lookup(fingerprint, "not_verified")
            raise
        self._gateway.log_public_lookup(fingerprint, "verified_read")
        return result, current


def _address(key: str, query: str) -> str:
    if not KEY.fullmatch(key) or not query or query != query.strip():
        raise CoreError("invalid_request")
    if any(unicodedata.category(char).startswith("C") for char in query) or len(query.encode("utf-8")) > _QUERY_LIMIT:
        raise CoreError("invalid_request")
    return "https://" + HOST + "/w/index.php?title=Special%3ASearch&fulltext=1&search=" + quote(query, safe="")
