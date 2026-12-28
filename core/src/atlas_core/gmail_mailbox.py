"""The Gmail connector behind the mailbox contract (MAIL-09): read-only requests, and one sign-in kept in the Mac's Keychain.

The mail itself stays at Gmail. The index is given the sender, date and subject of recent messages; the words of a message are fetched only for the moment the
local model reads it (`words`), with those of its attachments after the safety check, and are written nowhere. What the model understood is what is kept.

The sign-in is Google's renewal token, stored as one Keychain item of this installation and nowhere else: no file, log or reply holds it. Each run trades it
for a short access token kept in memory. Only the fields of the `Mailbox` contract leave this module.
"""

from __future__ import annotations

import base64
import contextlib
import email
import email.policy
import email.utils
import json
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from html.parser import HTMLParser
from time import monotonic, time
from typing import Any, Protocol
from urllib.parse import urlencode

from . import understanding
from .access import GRANTED, MISSING, PermissionEvidence
from .attachment_review import MAX_REVIEW_MESSAGE_BYTES, read_attachments
from .connector_transport import request
from .mail import MAX_BODY_CHARS, MAX_FIELD_CHARS, Listed, ListPage, MailError
from .provider_mail_oauth import MailCredentials, renewed

SECRET = "gmail-sign-in"  # noqa: S105 # nosec B105 - the Keychain item's name; the value is one JSON object
_LIST = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
_ID = re.compile(r"[a-f0-9]{8,24}")
_PAGE = re.compile(r"[A-Za-z0-9_-]{1,512}")
_OK, _UNAUTHORIZED, _GONE = 200, 401, 404
_SPARE_SECONDS = 60
_LOOK_AGAIN_SECONDS = 15  # how long one look in the Keychain is good for
_ID_TIME_SHIFT = 20
_FIRST_YEAR = 2004  # Gmail's first
_BREAKS = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "table"})
RECENT = "newer_than:60d -in:chats -in:drafts"  # what the morning run looks at; anything older is searched at Gmail when the owner asks
_MOST = MAX_REVIEW_MESSAGE_BYTES * 4 // 3 + 100_000  # one whole message as Gmail sends it: base64, with a few fields around it
_BODY_WITH_FILES = 2_500  # characters of the message itself when files are read with it, so that both fit in one reading
_UNSPOKEN = frozenset({"script", "style", "head", "title"})


class Secrets(Protocol):
    """Where the sign-in is kept: the Mac's Keychain, under this installation's own names."""

    def get(self, name: str) -> str | None:
        """Return the named secret, or None."""

    def set(self, name: str, value: str) -> None:
        """Store the named secret."""

    def delete(self, name: str) -> None:
        """Remove the named secret."""


class GmailSignIn:
    """The kept Gmail sign-in: saved when the owner connects, removed when the owner disconnects, renewed when a run needs it."""

    def __init__(self, secrets: Secrets, *, transport: Callable[..., tuple[int, bytes]] = request, clock: Callable[[], float] = monotonic) -> None:
        self._secrets, self._transport, self._clock = secrets, transport, clock
        self._lock = threading.Lock()
        self._current: MailCredentials | None = None
        self._looked: tuple[float, dict[str, str] | None] | None = None

    def keep(self, client_id: str, client_secret: str, refresh_token: str) -> None:
        """Save a finished sign-in in the Keychain. Where the Keychain refuses, Gmail stays connected for this hour only and nothing is kept elsewhere."""
        with self._lock, contextlib.suppress(Exception):
            self._current, self._looked = None, None
            self._secrets.set(SECRET, json.dumps({"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token}))

    def forget(self) -> bool:
        """Remove the sign-in from the Keychain and from memory. False when the Keychain did not remove it."""
        with self._lock:
            self._current, self._looked = None, None
            try:
                self._secrets.delete(SECRET)
            except Exception:  # noqa: BLE001 - whatever the platform's own error is, the owner is told it was not removed
                return False
            return True

    def kept(self) -> bool:
        """Whether a sign-in is stored."""
        with self._lock:
            return self._stored() is not None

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
        """A working short-lived access, renewed at Google when the last one is about to end. OSError when there is no sign-in or Google refuses it."""
        with self._lock:
            stored = self._stored()
            if stored is None:
                self._current = None
                raise OSError("mail_connection_unavailable")
            if self._current is None or self._current.valid_until - _SPARE_SECONDS <= self._clock():
                self._current = renewed(stored["client_id"], stored["client_secret"], stored["refresh_token"], transport=self._transport, now=self._clock)
            return self._current

    def lapsed(self) -> None:
        """Google refused the access in memory: the next request renews it."""
        with self._lock:
            self._current = None


class GmailPermission:
    """Reading Gmail needs no permission of the operating system: the owner's sign-in is the permission, and without it there is none."""

    def __init__(self, source_type: str, sign_in: GmailSignIn, inner: Any) -> None:
        self._source_type, self._sign_in, self._inner = source_type, sign_in, inner

    def current(self, source_type: str) -> PermissionEvidence:
        """Return the evidence for the mail source from the kept sign-in, and for every other source from the platform."""
        if source_type != self._source_type:
            found: PermissionEvidence = self._inner.current(source_type)
            return found
        return PermissionEvidence(source_type, GRANTED if self._sign_in.kept() else MISSING, datetime.now(UTC))


class _Words(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._silent = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        """Start a new line at a block, and skip what is not text."""
        if tag in _UNSPOKEN:
            self._silent += 1
        elif tag in _BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        """End a skipped part."""
        if tag in _UNSPOKEN and self._silent:
            self._silent -= 1

    def handle_data(self, data: str) -> None:
        """Keep the words."""
        if not self._silent:
            self.parts.append(data)


def _plain(html: str) -> str:
    words = _Words()
    words.feed(html)
    lines = (" ".join(line.split()) for line in "".join(words.parts).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _body(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None or part.is_attachment():
        return ""  # nothing but attachments: the sender, the date and the subject are still worth finding
    text = str(part.get_content())
    return (_plain(text) if part.get_content_type() == "text/html" else text).replace("\x00", "")


def _header(message: EmailMessage, name: str) -> str:
    return " ".join(str(message.get(name, "")).split())[:MAX_FIELD_CHARS]


def _sorting_date(identity: str) -> str | None:
    """When Gmail made this identity, used only to copy the newest mail first; the message's own date is the one that is stored."""
    moment = (int(identity, 16) >> _ID_TIME_SHIFT) / 1000
    if not datetime(_FIRST_YEAR, 1, 1, tzinfo=UTC).timestamp() < moment < time() + 86_400:
        return None
    return datetime.fromtimestamp(moment, UTC).isoformat()


class GmailMailbox:
    """The `Mailbox` over the owner's Gmail. A Gmail message never changes, so its identity is also its version: a known message is not fetched again, and
    one deleted at Gmail is gone from the next listing, with what the model understood of it."""

    def __init__(self, sign_in: GmailSignIn, *, transport: Callable[..., tuple[int, bytes]] = request) -> None:
        self._sign_in, self._transport = sign_in, transport
        self.attachments_allowed: Callable[[], bool] = lambda: False  # the owner's switch, connected by the Core
        self.unopened: list[tuple[str, str]] = []  # the files of the message read last that were not opened: (name, reason)

    def _get(self, path: str, guard: Callable[[], None], most: int | None = None) -> dict[str, Any] | None:
        size = {} if most is None else {"most": most}
        for _ in range(2):  # a second try only after Google said the access had ended
            guard()
            try:
                token = self._sign_in.credentials().access_token
                status, raw = self._transport(
                    "GET", path, {"Authorization": f"Bearer {token}"}, None, require_public=True, before_send=self._sign_in.kept, **size
                )
            except OSError as error:
                raise MailError("too_large" if "connector_reply_too_large" in error.args else "source_unavailable") from None
            guard()
            if status == _UNAUTHORIZED:
                self._sign_in.lapsed()
                continue
            if status == _GONE:
                return None
            if status != _OK:
                break
            try:
                value = json.loads(raw)
            except (ValueError, RecursionError):
                break
            if isinstance(value, dict):
                return value
            break
        raise MailError("source_unavailable")  # never an empty mailbox: a failed look must not remove the copy

    def list_page(self, cursor: str | None, limit: int) -> ListPage:
        """Return one page of message identities, newest first."""
        return self.list_page_guarded(cursor, limit, lambda: None)

    def list_page_guarded(self, cursor: str | None, limit: int, checkpoint: Callable[[], None]) -> ListPage:
        """Return one page of recent message identities; spam and deleted mail are not part of Gmail's listing."""
        if cursor is not None and not _PAGE.fullmatch(cursor):
            raise MailError("source_unavailable")
        query = {"maxResults": str(limit), "q": RECENT, **({"pageToken": cursor} if cursor else {})}
        value = self._get(f"{_LIST}?{urlencode(query)}", checkpoint)
        rows, following = (value or {}).get("messages", []), (value or {}).get("nextPageToken")
        if value is None or not isinstance(rows, list) or not (following is None or (isinstance(following, str) and _PAGE.fullmatch(following))):
            raise MailError("source_unavailable")
        names = [str(row.get("id")) if isinstance(row, dict) else "" for row in rows]
        if not all(_ID.fullmatch(name) for name in names):
            raise MailError("source_unavailable")
        return ListPage([Listed(name, name, _sorting_date(name)) for name in names], following, coverage_limited=True)

    def read(self, message_id: str) -> dict[str, Any] | None:
        """Return the stored fields of one message, or None when it is gone."""
        return self.read_guarded(message_id, lambda: None)

    def read_guarded(self, message_id: str, checkpoint: Callable[[], None]) -> dict[str, Any] | None:
        """Return who sent one message, when and about what, never its body; None when it is gone or cannot be read as a message."""
        value = self._one(message_id, "metadata", checkpoint)
        headers = ((value or {}).get("payload") or {}).get("headers")
        if value is None or not isinstance(headers, list):
            return None
        message = EmailMessage()
        try:
            for name in ("From", "Subject", "Date"):
                said = next((h["value"] for h in headers if str(h["name"]).casefold() == name.casefold()), None)
                if said is not None:
                    message[name] = " ".join(str(said).split())
            return {**_fields(message_id, message, value.get("internalDate")), "body": ""}
        except (ValueError, TypeError, KeyError, LookupError, AssertionError, email.errors.MessageError):
            return None

    def words(self, message_id: str, checkpoint: Callable[[], None]) -> str | None:
        """The words of one message and of its attachments for the local model, fetched now and kept nowhere; None when it is gone."""
        self.unopened = []
        try:
            value = self._one(message_id, "raw", checkpoint, _MOST)
        except MailError as error:
            if "too_large" not in error.args:
                raise
            self.unopened = [("", "too_large")]  # one huge message never stops the reading of the others
            return None
        if value is None or not isinstance(value.get("raw"), str):
            return None
        try:
            raw = base64.b64decode(value["raw"] + "=" * (-len(value["raw"]) % 4), altchars=b"-_", validate=True)
            message = email.message_from_bytes(raw, policy=email.policy.default)
            found, body = _fields(message_id, message, value.get("internalDate")), _body(message)
        except (ValueError, TypeError, LookupError, AssertionError, email.errors.MessageError):
            return None
        head = f"From: {found['sender']}\nSubject: {found['subject']}\n"
        files = self._files(raw, understanding.MAX_TEXT - len(head) - min(len(body), _BODY_WITH_FILES) - 2, checkpoint)
        return f"{head}{body[:_BODY_WITH_FILES]}\n\n{files}" if files else head + body[: MAX_BODY_CHARS + 1]

    def _files(self, raw: bytes, room: int, checkpoint: Callable[[], None]) -> str:
        if not self.attachments_allowed():
            return ""

        def current() -> bool:
            checkpoint()
            return self.attachments_allowed()

        found, self.unopened = read_attachments(raw, room, current)
        return found

    def _one(self, message_id: str, form: str, checkpoint: Callable[[], None], most: int | None = None) -> dict[str, Any] | None:
        if not _ID.fullmatch(message_id):
            return None
        value = self._get(f"{_LIST}/{message_id}?format={form}", checkpoint, most)
        return value if value is not None and value.get("id") == message_id else None


def _fields(message_id: str, message: EmailMessage, internal: Any) -> dict[str, Any]:
    return {
        "message_id": message_id,
        "sender": _header(message, "From") or "(unknown sender)",
        "date": _received(message, internal).isoformat(),
        "subject": _header(message, "Subject") or "(no subject)",
    }


def _received(message: EmailMessage, internal: Any) -> datetime:
    """The message's own date, or the time Gmail received it when that header is missing or not a date."""
    try:
        written = email.utils.parsedate_to_datetime(str(message.get("Date")))
        return written if written.tzinfo else written.replace(tzinfo=UTC)
    except (ValueError, TypeError):
        return datetime.fromtimestamp(int(internal) / 1000, UTC)
