"""The owner's Gmail sign-in material for the live provider connector.

Only OAuth credentials are kept in the installation's Keychain. Message bodies,
attachments and search results remain at the provider and are never indexed here.
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable
from time import monotonic
from typing import Protocol

from .connector_transport import request
from .provider_mail_oauth import MailCredentials, renewed

SECRET = "gmail-sign-in"  # noqa: S105 # nosec B105 - Keychain item name, never the secret value
_SPARE_SECONDS = 60
_LOOK_AGAIN_SECONDS = 15


class Secrets(Protocol):
    """The installation's Keychain-backed secret store."""

    def get(self, name: str) -> str | None:
        """Return the named secret, or None."""

    def set(self, name: str, value: str) -> None:
        """Store the named secret."""

    def delete(self, name: str) -> None:
        """Remove the named secret."""


class GmailSignIn:
    """Keep and renew the owner's Gmail OAuth refresh token without storing mail."""

    def __init__(self, secrets: Secrets, *, transport: Callable[..., tuple[int, bytes]] = request, clock: Callable[[], float] = monotonic) -> None:
        self._secrets, self._transport, self._clock = secrets, transport, clock
        self._lock = threading.Lock()
        self._current: MailCredentials | None = None
        self._looked: tuple[float, dict[str, str] | None] | None = None

    def keep(self, client_id: str, client_secret: str, refresh_token: str) -> None:
        """Save a completed sign-in in the Keychain; never write it to a file."""
        with self._lock, contextlib.suppress(Exception):
            self._current, self._looked = None, None
            self._secrets.set(SECRET, json.dumps({"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token}))

    def forget(self) -> bool:
        """Remove the sign-in from the Keychain and memory."""
        with self._lock:
            self._current, self._looked = None, None
            try:
                self._secrets.delete(SECRET)
            except Exception:  # noqa: BLE001 - the owner is told removal failed, without leaking platform details
                return False
            return True

    def kept(self) -> bool:
        """Whether a sign-in is stored."""
        with self._lock:
            return self._stored() is not None

    def refresh_token(self) -> str | None:
        """The kept grant's token, only for ending it at Google; None when nothing is stored."""
        with self._lock:
            stored = self._stored()
            return None if stored is None else stored["refresh_token"]

    def _stored(self) -> dict[str, str] | None:
        now = self._clock()
        if self._looked is not None and now - self._looked[0] < _LOOK_AGAIN_SECONDS:
            return self._looked[1]
        found: dict[str, str] | None = None
        try:
            value = json.loads(self._secrets.get(SECRET) or "null")
            if isinstance(value, dict) and set(value) == {"client_id", "client_secret", "refresh_token"} and all(isinstance(v, str) for v in value.values()):
                found = value
        except ValueError:
            found = None
        self._looked = (now, found)
        return found

    def credentials(self) -> MailCredentials:
        """Return a working access token, renewing it with Google when needed."""
        with self._lock:
            stored = self._stored()
            if stored is None:
                self._current = None
                raise OSError("mail_connection_unavailable")
            if self._current is None or self._current.valid_until - _SPARE_SECONDS <= self._clock():
                self._current = renewed(stored["client_id"], stored["client_secret"], stored["refresh_token"], transport=self._transport, now=self._clock)
            return self._current

    def lapsed(self) -> None:
        """Forget a rejected access token so the next request renews it."""
        with self._lock:
            self._current = None
