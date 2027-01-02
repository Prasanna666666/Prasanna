"""One owner-confirmed desktop authorization attempt for read-only mail. No browser launch, listener, or token persistence.
A renewal token is handed only to the `keep` function the host gives (the Keychain, MAIL-09); the credentials a session holds never carry it."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, TypeGuard
from urllib.parse import parse_qsl, urlencode, urlsplit

from .connector_transport import request

_GOOGLE_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
_GOOGLE_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"  # used only for a message the owner approved (mail_send)
_GRAPH_SCOPE = "https://graph.microsoft.com/Mail.Read"
_PROVIDERS = {
    "gmail": ("https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", _GOOGLE_SCOPE),
    "outlook": (
        "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        _GRAPH_SCOPE,
    ),
}
_CLIENT_IDS = {
    "gmail": re.compile(r"[A-Za-z0-9_-]{1,140}[.]apps[.]googleusercontent[.]com"),
    "outlook": re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}"),
}
_CALLBACK = "/atlas/mail/callback"
_VALUE = re.compile(r"[A-Za-z0-9._~+/-]+={0,2}")
_ATTEMPT_SECONDS = 300
_MIN_PORT, _MAX_PORT = 1024, 65535
_MAX_TOKEN_BYTES = 8192
_MAX_CALLBACK_BYTES = 16_384
_MAX_LIFETIME = 86_400
_HTTP_OK = 200


@dataclass(frozen=True)
class MailCredentials:
    """Credentials for a mail provider: the provider, the granted scope and when they stop being valid."""

    provider: str
    scope: str
    valid_until: float
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    can_send: bool = False


@dataclass(frozen=True)
class _Attempt:
    owner: str
    provider: str
    client_id: str
    redirect: str
    expires: float
    state: str = field(repr=False)
    verifier: str = field(repr=False)


def _urls(attempt: _Attempt) -> tuple[str, str, str]:
    return _PROVIDERS[attempt.provider]


def _authorization_url(attempt: _Attempt, *, lasting: bool = False) -> str:
    endpoint, _, scope = _urls(attempt)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    fields = {
        "client_id": attempt.client_id,
        "scope": f"{scope} {_GOOGLE_SEND_SCOPE}" if attempt.provider == "gmail" else scope,
        "redirect_uri": attempt.redirect,
        "response_type": "code",
        "state": attempt.state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    if lasting and attempt.provider == "gmail":
        fields |= {"access_type": "offline", "prompt": "select_account consent"}  # Google gives a renewal token only with a fresh consent
    return endpoint + "?" + urlencode(fields)


def _callback_fields(callback: str, attempt: _Attempt) -> list[tuple[str, str]]:
    try:
        if len(callback) > _MAX_CALLBACK_BYTES or any(not char.isascii() or not char.isprintable() or char.isspace() for char in callback):
            raise ValueError
        parts = urlsplit(callback)
        if callback.partition("?")[0] != attempt.redirect or parts.fragment or parts.username is not None or not parts.query:
            raise ValueError
        return parse_qsl(parts.query, keep_blank_values=True, max_num_fields=12, strict_parsing=True)
    except ValueError:
        raise OSError("mail_sign_in_callback_invalid") from None


def _returned_code(callback: str, attempt: _Attempt) -> str:
    fields = _callback_fields(callback, attempt)
    values = dict(fields)
    state = values.get("state", "")
    if len(fields) != len(values) or not state.isascii() or not secrets.compare_digest(state, attempt.state):
        raise OSError("mail_sign_in_callback_invalid")
    if "error" in values:
        raise OSError("mail_sign_in_declined")
    code = values.get("code", "")
    if not 1 <= len(code) <= _MAX_TOKEN_BYTES or not _VALUE.fullmatch(code):
        raise OSError("mail_sign_in_callback_invalid")
    return code


def _token_result(raw: bytes, provider: str, now: float) -> MailCredentials:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise OSError("mail_sign_in_reply_invalid") from None
    if not isinstance(value, dict) or value.get("error") or str(value.get("token_type", "")).lower() != "bearer":
        raise OSError("mail_sign_in_reply_invalid")
    scope = value.get("scope")
    granted = set(scope.split()) if isinstance(scope, str) else set()
    actual = _checked_read_scope(provider, granted)
    token, refresh, seconds = value.get("access_token"), value.get("refresh_token"), value.get("expires_in")
    if not _is_token(token) or (refresh is not None and not _is_token(refresh)) or type(seconds) is not int or not 1 <= seconds <= _MAX_LIFETIME:
        raise OSError("mail_sign_in_reply_invalid")
    return MailCredentials(
        provider, actual, now + seconds, token, None, can_send=provider == "gmail" and _GOOGLE_SEND_SCOPE in granted
    )  # a session never retains a refresh credential


def _renewal_token(raw: bytes) -> str | None:
    """The renewal token in an already checked reply, for the host's `keep` only."""
    token = json.loads(raw).get("refresh_token")
    return token if _is_token(token) else None


def renewed(
    client_id: str, client_secret: str, refresh_token: str, *, transport: Callable[..., tuple[int, bytes]] = request, now: Callable[[], float] = monotonic
) -> MailCredentials:
    """Trade a kept Gmail renewal token for a new short access. OSError when Google refuses it."""
    if not _CLIENT_IDS["gmail"].fullmatch(client_id) or not _is_token(refresh_token):
        raise OSError("mail_connection_unavailable")
    fields = {"client_id": client_id, "grant_type": "refresh_token", "refresh_token": refresh_token}
    if client_secret:
        fields["client_secret"] = client_secret
    status, content = transport(
        "POST",
        _PROVIDERS["gmail"][1],
        {"Content-Type": "application/x-www-form-urlencoded"},
        urlencode(fields).encode("ascii"),
        require_public=True,
        before_send=lambda: True,  # the caller holds the sign-in; it checks the owner's grant before and after
    )
    if status != _HTTP_OK:
        raise OSError("mail_connection_unavailable")
    return _token_result(content, "gmail", now())


def _checked_read_scope(provider: str, scopes: set[str]) -> str:
    if provider == "gmail" and _GOOGLE_SCOPE in scopes and scopes <= {_GOOGLE_SCOPE, _GOOGLE_SEND_SCOPE}:
        return _GOOGLE_SCOPE
    if provider == "outlook":
        normalized = {scope.removeprefix("https://graph.microsoft.com/").lower() for scope in scopes}
        if "mail.read" in normalized and normalized <= {"mail.read", "offline_access"}:
            return "Mail.Read"
    raise OSError("mail_sign_in_scope_mismatch")


def _is_token(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and 1 <= len(value) <= _MAX_TOKEN_BYTES and _VALUE.fullmatch(value) is not None


class DesktopMailOAuth:
    """OAuth sign-in for mail providers from the desktop, tracking one pending attempt at a time."""

    def __init__(
        self,
        *,
        transport: Callable[..., tuple[int, bytes]] = request,
        clock: Callable[[], float] = monotonic,
        keep: Callable[[str, str, str], None] | None = None,
        client_secret: str = "",
    ) -> None:
        self._transport, self._clock, self._keep = transport, clock, keep
        if client_secret and not _is_token(client_secret):
            raise OSError("mail_sign_in_unavailable")
        self._client_secret = client_secret  # Google issues one even to desktop clients and often refuses the exchange without it
        self._attempt: _Attempt | None = None
        self._exchanging: _Attempt | None = None
        self._lock = threading.Lock()

    def begin(self, owner: str, provider: str, client_id: str, port: int, *, current: Callable[[], bool]) -> str:
        """Start an OAuth sign-in for the owner and provider on the given port and return the sign-in address."""
        if (
            not owner
            or not current()
            or type(port) is not int
            or not _MIN_PORT <= port <= _MAX_PORT
            or provider not in _CLIENT_IDS
            or not _CLIENT_IDS[provider].fullmatch(client_id)
        ):
            raise OSError("mail_sign_in_unavailable")
        with self._lock:
            if not current():
                raise OSError("mail_sign_in_unavailable")
            self._exchanging = None
            redirect = f"http://127.0.0.1:{port}" + _CALLBACK
            self._attempt = _Attempt(
                owner, provider, client_id, redirect, self._clock() + _ATTEMPT_SECONDS, secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            )
            return _authorization_url(self._attempt, lasting=self._keep is not None)

    def cancel(self, owner: str) -> None:
        """Cancel the pending sign-in attempt for the owner, if there is one."""
        with self._lock:
            if self._attempt is not None and self._attempt.owner == owner:
                self._attempt = None
            if self._exchanging is not None and self._exchanging.owner == owner:
                self._exchanging = None

    def _consume(self, owner: str, callback: str, current: Callable[[], bool]) -> tuple[_Attempt, str]:
        with self._lock:
            attempt = self._attempt
            if attempt is None or attempt.owner != owner or attempt.expires <= self._clock() or not current():
                raise OSError("mail_sign_in_unavailable")
            try:
                code = _returned_code(callback, attempt)
            except OSError as error:
                if error.args == ("mail_sign_in_declined",):
                    self._attempt = None
                raise
            self._attempt = None
            self._exchanging = attempt
            return attempt, code

    def finish(self, owner: str, callback: str, *, current: Callable[[], bool]) -> MailCredentials:
        """Complete a sign-in from its callback, exchange the code for credentials and return them."""
        attempt, code = self._consume(owner, callback, current)
        try:
            return self._exchange(attempt, code, current)
        finally:
            with self._lock:
                if self._exchanging is attempt:
                    self._exchanging = None

    def _exchange(self, attempt: _Attempt, code: str, current: Callable[[], bool]) -> MailCredentials:
        _, endpoint, scope = _urls(attempt)
        fields = {
            "client_id": attempt.client_id,
            "redirect_uri": attempt.redirect,
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": attempt.verifier,
        }
        if attempt.provider == "outlook":
            fields["scope"] = scope
        elif self._client_secret:
            fields["client_secret"] = self._client_secret

        def still_current() -> bool:
            with self._lock:
                pending = self._exchanging is attempt
            return pending and current() and self._clock() < attempt.expires

        if not still_current():
            raise OSError("mail_sign_in_unavailable")
        status, content = self._transport(
            "POST",
            endpoint,
            {"Content-Type": "application/x-www-form-urlencoded"},
            urlencode(fields).encode("ascii"),
            require_public=True,
            before_send=still_current,
        )
        if status != _HTTP_OK or not still_current():
            raise OSError("mail_sign_in_unavailable")
        credentials = _token_result(content, attempt.provider, self._clock())
        lasting = _renewal_token(content) if self._keep is not None and attempt.provider == "gmail" else None
        if self._keep is not None and lasting is not None:
            self._keep(attempt.client_id, self._client_secret, lasting)
        return credentials
