"""One fixed X endpoint, called only by an exact owner-authorized read. No polling, search or writes."""

from __future__ import annotations

import json
import re
import secrets
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from threading import RLock
from time import monotonic
from typing import Any

from .connector_transport import request
from .errors import CoreError

# https://docs.x.com/x-api/users/get-posts
_HOST = "https://api.x.com"
MAX_POSTS = 5
_TEXT = 360
_HTTP_READY = 200
_RATE_LIMIT = 429
_ID = re.compile(r"[1-9][0-9]{0,18}")
_TOKEN = re.compile(r"[A-Za-z0-9._~+%=/\-]{20,1024}")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]
_PREVIEW_SECONDS = 120
_READ_SPACING_SECONDS = 60
_MAX_PENDING = 12
_ACKNOWLEDGEMENT = "up_to_five_metered_post_reads"


def accepts_id(value: str) -> bool:
    """Return whether a value is a well-formed identifier."""
    return _ID.fullmatch(value) is not None


def _post(row: Any, selected: str, now: datetime) -> dict[str, object]:
    if not isinstance(row, dict):
        raise CoreError("network_unavailable")
    identity, account, published, text = (row.get(field) for field in ("id", "author_id", "created_at", "text"))
    if (
        not isinstance(identity, str)
        or not accepts_id(identity)
        or account != selected
        or not isinstance(text, str)
        or not isinstance(published, str)
        or not _UTC.fullmatch(published)
    ):
        raise CoreError("network_unavailable")
    try:
        if datetime.fromisoformat(published) > now:
            raise ValueError
    except (TypeError, ValueError):
        raise CoreError("network_unavailable") from None
    inert = " ".join("".join(" " if unicodedata.category(char).startswith("C") else char for char in text).split())
    if not inert:
        raise CoreError("network_unavailable")
    return {"id": identity, "published": published, "text": inert[:_TEXT], "shortened": len(inert) > _TEXT}


def _parse(blob: bytes, selection: str, now: datetime) -> dict[str, object]:
    try:
        raw = json.loads(blob)
    except (ValueError, RecursionError):
        raise CoreError("network_unavailable") from None
    if not isinstance(raw, dict) or raw.get("errors"):
        raise CoreError("network_unavailable")
    meta = raw.get("meta")
    if not isinstance(meta, dict):
        raise CoreError("network_unavailable")
    count = meta.get("result_count")
    if type(count) is not int or not 0 <= count <= MAX_POSTS:
        raise CoreError("network_unavailable")
    rows = raw.get("data", [] if count == 0 else None)
    if not isinstance(rows, list) or len(rows) != count:
        raise CoreError("network_unavailable")
    posts = [_post(row, selection, now) for row in rows]
    if len({post["id"] for post in posts}) != len(posts):
        raise CoreError("network_unavailable")
    return {
        "account": selection,
        "posts": posts,
        "more": isinstance(meta.get("next_token"), str),
        "trust": "untrusted",
        "authority": "none",
        "limit": MAX_POSTS,
    }


def read_authorized_page(
    selection: str,
    bearer: str,
    now: datetime,
    *,
    start_approved_read: Callable[[str, int], bool],
    owner_active: Callable[[], bool],
    transport: Transport | None = None,
) -> dict[str, object]:
    """The callback consumes an externally reviewed one-use permit bound to this account and response cap."""
    if not accepts_id(selection) or _TOKEN.fullmatch(bearer) is None:
        raise CoreError("invalid_request")
    if not owner_active() or not start_approved_read(selection, MAX_POSTS) or not owner_active():
        raise CoreError("forbidden")
    url = f"{_HOST}/2/users/{selection}/tweets?max_results={MAX_POSTS}&tweet.fields=author_id,created_at"
    headers = {"Authorization": f"Bearer {bearer}", "Accept": "application/json", "User-Agent": "Atlas-Local-Interests"}
    try:
        status, blob = (
            transport("GET", url, headers, None) if transport is not None else request("GET", url, headers, None, require_public=True, before_send=owner_active)
        )
    except OSError:
        raise CoreError("network_unavailable" if owner_active() else "forbidden") from None
    if not owner_active():
        raise CoreError("forbidden")
    if status == _RATE_LIMIT:
        raise CoreError("network_busy")
    if status in {401, 403}:
        raise CoreError("forbidden")
    if status != _HTTP_READY:
        raise CoreError("network_unavailable")
    result = _parse(blob, selection, now)
    if not owner_active():
        raise CoreError("forbidden")
    return result


class TimelineSession:
    """Ephemeral, per-owner spend permits. No bearer token, timeline or result is persisted."""

    def __init__(
        self,
        *,
        transport: Transport | None = None,
        timer: Callable[[], float] = monotonic,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._transport, self._timer, self._clock = transport, timer, clock
        self._mutex = RLock()
        self._pending: dict[str, tuple[str, str, float]] = {}
        self._next_read = 0.0

    def preview(self, owner: str, account: str, *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Preview an X timeline account for the owner, refusing a malformed account identifier."""
        if not accepts_id(account):
            raise CoreError("invalid_request")
        with self._mutex:
            if not owner_active():
                raise CoreError("forbidden")
            now = self._timer()
            self._pending = {ticket: fields for ticket, fields in self._pending.items() if fields[2] > now and fields[0] != owner}
            if len(self._pending) >= _MAX_PENDING:
                raise CoreError("network_busy")
            ticket = secrets.token_hex(24)
            self._pending[ticket] = (owner, account, now + _PREVIEW_SECONDS)
        return {"account": account, "limit": MAX_POSTS, "ticket": ticket, "expires_in": _PREVIEW_SECONDS, "may_use_credits": True}

    def read(self, owner: str, body: dict[str, str], *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Read the X timeline for the owner with the given body, if the owner is still active."""
        if body["credit_consent"] != _ACKNOWLEDGEMENT:
            raise CoreError("forbidden")

        def claim(account: str, limit: int) -> bool:
            with self._mutex:
                now = self._timer()
                ticket = body["ticket"]
                entry = self._pending.get(ticket)
                if entry is None or entry[:2] != (owner, account) or entry[2] <= now or limit != MAX_POSTS or not owner_active():
                    return False
                del self._pending[ticket]  # lost replies/rate-limit failures never automatically repeat a billed operation
                if now < self._next_read:
                    raise CoreError("network_busy")
                self._next_read = now + _READ_SPACING_SECONDS
                return True

        return read_authorized_page(
            body["account"], body["bearer"], self._clock(), start_approved_read=claim, owner_active=owner_active, transport=self._transport
        )
