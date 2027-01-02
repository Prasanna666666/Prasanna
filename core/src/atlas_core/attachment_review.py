"""Quarantined attachment extraction for the separately granted provider-backed Mail Attachments source.

This consumes one owner-selected, version-bound RFC 822 message snapshot. It never
downloads an attachment, follows a filename, reads the Mail store itself, or writes
anything. The caller must grant both the Mail and the distinct attachment authority.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import secrets
import threading
import time
import unicodedata
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from itertools import islice
from pathlib import PurePosixPath
from typing import Any, Protocol, cast

from . import attachment_check
from .document_formats import EXTRACTORS, MAX_BYTES, Extracted, ExtractionError, delimited_location
from .document_worker import BINARY_FORMATS, extract_binary
from .errors import CoreError

MAX_REVIEW_MESSAGE_BYTES = 6_000_000
REVIEW_WINDOW_SECONDS = 180
REVIEW_DISPLAY_CHARS = 100_000
_MAX_PARTS = 96
_MAX_DEPTH = 8
_MAX_NAME = 160
_MAX_LINES = 90_000
_DELIMITERS = {".csv": ",", ".tsv": "\t"}
_SEARCH_PARTS = 3
_SEARCH_HITS = 8
_SEARCH_CONTEXT = 80
_SEARCH_QUERY = 120
_SEARCH_BUDGET = 5.0
_ATTACHMENT_FORMATS = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".qif": "application/qif",
    ".ofx": "application/x-ofx",
    ".ics": "text/calendar",
    ".xml": "application/xml",
    ".zip": "application/zip",
}
_IMAGE_SIGNATURES = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".heic": "image/heic"}
_HEIC_FILE_TYPE_LIMIT = 256
_HEIC_HEADER_BYTES = 16
_HEIC_STILL_BRANDS = {b"heic", b"heix"}
_HEIC_SEQUENCE_BRANDS = {b"msf1", b"hevc", b"hevx"}
_NAME_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069/\\]")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_REVIEW_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_DELIMITER_CANDIDATE = re.compile(rb"(?m)^--[^\r\n]{1,200}\r?$")


class AttachmentRefused(Exception):
    """A closed status code, never a MIME parser error containing private data."""


class AttachmentSnapshotChanged(OSError):
    """A selected file, its containing mailbox or its listed revision changed."""


def bind_review_authority(
    body_scope: str,
    attachment_scope: str,
    grant_id: Callable[[str], str | None],
    retain_granted: Callable[[dict[str, str]], set[str]],
    owner_current: Callable[[], bool],
) -> Callable[[], bool]:
    """Freeze two distinct grant generations and one verified owner for an entire review."""
    if not owner_current() or body_scope == attachment_scope:
        raise AttachmentRefused("attachment_permission_changed")
    body_grant, attachment_grant = grant_id(body_scope), grant_id(attachment_scope)
    if body_grant is None or attachment_grant is None:
        raise AttachmentRefused("attachment_permission_changed")
    grants = {body_scope: body_grant, attachment_scope: attachment_grant}

    def current() -> bool:
        return owner_current() and retain_granted(grants.copy()) == grants.keys() and owner_current()

    _require_authority(current)
    return current


@dataclass(frozen=True)
class SelectedAttachment:
    """A mail attachment the owner chose to review: its message digest and its part path inside the message."""

    message_sha256: str
    part: tuple[int, ...]


@dataclass(frozen=True)
class ReviewedAttachment:
    """A reviewed attachment: the selection it came from plus the digest of its body."""

    selection: SelectedAttachment
    body_sha256: str
    name: str
    format: str
    status: str
    extracted: Extracted | None
    ocr_bytes: bytes | None = None
    scan_pages: tuple[int, ...] = ()

    @property
    def evidence_id(self) -> str:
        """Return a stable evidence identifier derived from the message digest and part path."""
        identity = self.selection.message_sha256 + ":" + ".".join(str(x) for x in self.selection.part)
        return "att-" + hashlib.sha256(identity.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class MailboxAttachmentTarget:
    """A mailbox attachment target: its source ID and the body version it was found at."""

    source_id: str
    body_version: str
    listing_version: str


class ChosenMailReader(Protocol):
    """Mail reader that finds and reads attachments for review."""

    def attachment_review_available(self, current_authority: Callable[[], bool]) -> bool:
        """Report whether attachment review can run now under the current authority check."""
        ...

    def review_attachment_choices(self, source_id: str, expected_body: str, current_authority: Callable[[], bool]) -> dict[str, Any]:
        """Return the attachment choices in an expected message body, after checking authority."""
        ...

    def review_attachment(
        self,
        source_id: str,
        expected_body: str,
        selection: SelectedAttachment,
        current_authority: Callable[[], bool],
    ) -> ReviewedAttachment:
        """Review one attachment of a message and return its reviewed result."""
        ...

    def attachment_search_targets(self, limit: int, current_authority: Callable[[], bool]) -> tuple[tuple[MailboxAttachmentTarget, ...], bool]:
        """Return up to a limit of mailbox attachment targets the current authority allows."""
        ...

    def search_attachment_message(
        self,
        target: MailboxAttachmentTarget,
        pattern: re.Pattern[str],
        current_authority: Callable[[], bool],
        before_deadline: Callable[[], bool],
    ) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]], bool]:
        """Search the mailbox for one message that holds the given attachment."""
        ...

    def inspect_mailbox_attachment(
        self,
        target: MailboxAttachmentTarget,
        selection: SelectedAttachment,
        current_authority: Callable[[], bool],
    ) -> ReviewedAttachment:
        """Inspect one mailbox attachment and return its review display."""
        ...


@dataclass(frozen=True)
class _ReviewTicket:
    ticket: str
    owner: str
    source_id: str
    body_digest: str
    mime_digest: str
    paths: frozenset[tuple[int, ...]]
    labels: tuple[tuple[tuple[int, ...], str], ...]
    authority: Callable[[], bool]
    expires: float


class ActiveAttachmentReview:
    """One memory-only review, bound to an exact owner and frozen grants. No bytes are retained."""

    def __init__(self, mail: ChosenMailReader, clock: Callable[[], float] = time.monotonic) -> None:
        self._mail, self._clock = mail, clock
        self._lock = threading.RLock()
        self._search_lock = threading.Lock()
        self._current: _ReviewTicket | None = None
        self._epoch = 0

    def begin(self, owner: str, source_id: str, body_digest: str, authority: Callable[[], bool]) -> dict[str, Any]:
        """Start a review ticket for a source and body digest, checking owner authority and input format first."""
        _require_authority(authority)
        if not owner or not source_id or not _SHA256.fullmatch(body_digest):
            raise AttachmentRefused("attachment_selection_invalid")
        with self._lock:
            self._epoch += 1
            active = self._epoch
            self._current = None

        def still_open() -> bool:
            with self._lock:
                running = self._epoch == active
            if not running or not authority():
                return False
            with self._lock:
                return self._epoch == active

        found = self._mail.review_attachment_choices(source_id, body_digest, still_open)
        choices = found["choices"]
        labels = tuple((tuple(choice["path"]), choice["name"]) for choice in choices)
        ticket = _ReviewTicket(
            secrets.token_hex(16),
            owner,
            source_id,
            body_digest,
            found["message_sha256"],
            frozenset(path for path, _ in labels),
            labels,
            authority,
            self._clock() + REVIEW_WINDOW_SECONDS,
        )
        _require_authority(still_open)
        with self._lock:
            if self._epoch != active:
                raise AttachmentRefused("attachment_selection_invalid")
            self._current = ticket
        return {"ticket": ticket.ticket, "choices": choices, "blocked": found["blocked"]}

    def _selected(self, owner: str, token: str, parts: tuple[tuple[int, ...], ...]) -> _ReviewTicket:
        if not _REVIEW_TOKEN.fullmatch(token):
            raise AttachmentRefused("attachment_selection_invalid")
        with self._lock:
            current = self._current
            if (
                current is None
                or current.owner != owner
                or not secrets.compare_digest(current.ticket, token)
                or not all(part in current.paths for part in parts)
            ):
                raise AttachmentRefused("attachment_selection_invalid")
            return current

    def _read_selected(self, current: _ReviewTicket, part: tuple[int, ...]) -> ReviewedAttachment:
        def valid() -> bool:
            return self._ticket_is_current(current)

        _require_authority(valid)
        result = self._mail.review_attachment(current.source_id, current.body_digest, SelectedAttachment(current.mime_digest, part), valid)
        _require_authority(valid)
        return result

    def inspect(self, owner: str, ticket: str, part: tuple[int, ...]) -> ReviewedAttachment:
        """Read the selected attachment part and return its reviewed result."""
        return self._read_selected(self._selected(owner, ticket, (part,)), part)

    def search(self, owner: str, ticket: str, parts: tuple[tuple[int, ...], ...], query: str) -> dict[str, Any]:
        """Search only the exact parts explicitly submitted under one still-current review."""
        literal = query.strip()
        if not 1 <= len(literal) <= _SEARCH_QUERY or not literal.isprintable() or not 1 <= len(parts) <= _SEARCH_PARTS or len(set(parts)) != len(parts):
            raise CoreError("invalid_request")
        current = self._selected(owner, ticket, parts)  # validate all parts before reading one
        if not self._search_lock.acquire(blocking=False):
            raise CoreError("conflict")
        try:
            return self._search_parts(current, parts, literal)
        finally:
            self._search_lock.release()

    def _search_parts(self, current: _ReviewTicket, parts: tuple[tuple[int, ...], ...], literal: str) -> dict[str, Any]:
        deadline = self._clock() + _SEARCH_BUDGET
        pattern = re.compile(re.escape(literal), re.IGNORECASE)
        results: list[dict[str, Any]] = []
        labels = dict(current.labels)
        for part in parts:
            if results and self._clock() >= deadline:
                break  # one already-running bounded extraction may finish; do not start a slow second part
            try:
                result = self._read_selected(current, part)
                results.append(_search_reviewed(result, pattern))
            except AttachmentRefused as refused:
                if str(refused) != "attachment_unsupported_format":
                    raise
                _require_authority(lambda: self._ticket_is_current(current))
                results.append({"path": list(part), "name": labels[part], "status": "unavailable", "matches": [], "limited": False})
        _require_authority(lambda: self._ticket_is_current(current))
        return {"parts": results, "remaining": len(parts) - len(results)}

    def _ticket_is_current(self, ticket: _ReviewTicket) -> bool:
        with self._lock:
            active = self._current is ticket and self._clock() < ticket.expires
        if not active or not ticket.authority():
            return False
        with self._lock:
            return self._current is ticket and self._clock() < ticket.expires

    def may_deliver(self, owner: str, token: str) -> bool:
        """Report whether the ticket is current and may still deliver its result to this owner."""
        with self._lock:
            ticket = self._current
            if ticket is None or ticket.owner != owner or not secrets.compare_digest(ticket.ticket, token):
                return False
        return self._ticket_is_current(ticket)

    def clear(self) -> None:
        """Drop all active review tickets."""
        with self._lock:
            self._epoch += 1
            self._current = None

    def close(self, owner: str, ticket: str) -> None:
        """Close a review ticket for this owner."""
        with self._lock:
            current = self._current
            if current is None or current.owner != owner or current.ticket != ticket:
                raise AttachmentRefused("attachment_selection_invalid")
            self.clear()


class MailAttachmentAuthority:
    """A session-only owner opt-in separate from Ask and tied to the exact Mail grant."""

    def __init__(self, mail: str, attachment: str, body_grant: Callable[[], str | None]) -> None:
        self._mail, self._attachment, self._body_grant = mail, attachment, body_grant
        self._current: tuple[str, str] | None = None
        self._lock = threading.RLock()

    def _active(self) -> dict[str, str]:
        mail_grant = self._body_grant()
        with self._lock:
            if self._current is not None and self._current[0] != mail_grant:
                self._current = None
            if mail_grant is None:
                return {}
            result = {self._mail: mail_grant}
            if self._current is not None:
                result[self._attachment] = self._current[1]
            return result

    def grant_id(self, scope: str) -> str | None:
        """Return the grant identifier active for a scope, or None when none is active."""
        return self._active().get(scope)

    def retain(self, observed: dict[str, str]) -> set[str]:
        """Return the observed keys whose values still match the active grants."""
        current = self._active()
        return {key for key, value in observed.items() if current.get(key) == value}

    def status(self, enabled: bool | None, owner_current: Callable[[], bool]) -> dict[str, bool]:
        """Report the attachment review status for the owner, given the enabled flag and owner check."""
        if not owner_current():
            raise CoreError("forbidden")
        if enabled is None:
            current = self._active()
            return {"enabled": self._attachment in current, "mail_access": self._mail in current}
        if not enabled:
            with self._lock:
                self._current = None
            return {"enabled": False, "mail_access": self._body_grant() is not None}
        body = self._body_grant()
        if body is None:
            raise CoreError("source_denied")
        with self._lock:
            if not owner_current() or self._body_grant() != body:
                raise CoreError("source_denied")
            if self._current is None or self._current[0] != body:
                self._current = (body, secrets.token_hex(16))
        return {"enabled": True, "mail_access": True}


_MAILBOX_MAX_MESSAGES = 40_000
_MAILBOX_PAGE = 12
_MAILBOX_HITS_PER_MESSAGE = 4
_MAILBOX_TTL = 15 * 60


@dataclass(frozen=True)
class _MailboxSearch:
    token: str
    owner: str
    query_digest: str
    targets: tuple[MailboxAttachmentTarget, ...]
    partial_index: bool
    authority: Callable[[], bool]
    expires: float


class ActiveMailboxAttachmentSearch:
    """One explicit, read-only snapshot of indexed message identities, with no attachment text kept."""

    def __init__(self, mail: ChosenMailReader, clock: Callable[[], float]) -> None:
        self._mail, self._clock = mail, clock
        self._lock = threading.RLock()
        self._busy = threading.Lock()
        self._session: _MailboxSearch | None = None

    def begin(self, owner: str, query: str, authority: Callable[[], bool]) -> dict[str, Any]:
        """Start a mailbox search for a query after checking it is a short printable string and the authority holds."""
        text = query.strip()
        if not 1 <= len(text) <= _SEARCH_QUERY or not text.isprintable():
            raise CoreError("invalid_request")
        if not self._busy.acquire(blocking=False):
            raise CoreError("conflict")
        try:
            _require_authority(authority)
            targets, partial = self._mail.attachment_search_targets(_MAILBOX_MAX_MESSAGES, authority)
            session = _MailboxSearch(
                secrets.token_hex(16), owner, hashlib.sha256(text.encode("utf-8")).hexdigest(), targets, partial, authority, self._clock() + _MAILBOX_TTL
            )
            _require_authority(authority)
            with self._lock:
                self._session = session
            return {"ticket": session.token, "indexed_messages": len(targets), "partial_index": partial}
        finally:
            self._busy.release()

    def _selected(self, owner: str, ticket: str) -> _MailboxSearch:
        with self._lock:
            session = self._session
            if session is not None and session.expires <= self._clock():
                self._session = session = None
            if session is None or session.owner != owner or not _REVIEW_TOKEN.fullmatch(ticket) or not secrets.compare_digest(session.token, ticket):
                raise AttachmentRefused("attachment_selection_invalid")
        return session

    def _current(self, session: _MailboxSearch) -> bool:
        with self._lock:
            if self._session is not session or session.expires <= self._clock():
                return False
        if not session.authority():
            with self._lock:
                if self._session is session:
                    self._session = None
            return False
        with self._lock:
            return self._session is session and self._clock() < session.expires

    def may_deliver(self, owner: str, ticket: str) -> bool:
        """Report whether a search ticket is still current and may deliver to this owner."""
        try:
            return self._current(self._selected(owner, ticket))
        except AttachmentRefused:
            return False

    def close(self, owner: str, ticket: str) -> None:
        """Close a mailbox search ticket for this owner."""
        with self._lock:
            self._selected(owner, ticket)
            self._session = None

    def page(self, owner: str, ticket: str, offset: int, query: str) -> dict[str, Any]:
        """Return one page of search results from a ticket, filtered by the query."""
        session = self._selected(owner, ticket)
        text = query.strip()
        if (
            not 1 <= len(text) <= _SEARCH_QUERY
            or not text.isprintable()
            or not secrets.compare_digest(session.query_digest, hashlib.sha256(text.encode("utf-8")).hexdigest())
        ):
            raise CoreError("invalid_request")
        if type(offset) is not int or not 0 <= offset < len(session.targets):
            raise CoreError("invalid_request")
        if not self._busy.acquire(blocking=False):
            raise CoreError("conflict")
        try:
            return self._search_page(session, offset, re.compile(re.escape(text), re.IGNORECASE))
        finally:
            self._busy.release()

    def exact_attachment(self, owner: str, body: dict[str, Any]) -> tuple[ReviewedAttachment, Callable[[], bool]]:
        """Find the exact attachment in a ticket that matches a request body and return it with an authority check."""
        session = self._selected(owner, body["ticket"])
        target = next((row for row in session.targets if row.source_id == body["source_id"] and row.body_version == body["body_version"]), None)
        if target is None:
            raise AttachmentRefused("attachment_selection_invalid")
        selection = SelectedAttachment(body["message_sha256"], tuple(body["path"]))

        def current() -> bool:
            return self._current(session)

        _require_authority(current)
        found = self._mail.inspect_mailbox_attachment(target, selection, current)
        _require_authority(current)
        return found, current

    def inspect(self, owner: str, body: dict[str, Any]) -> dict[str, Any]:
        """Return the display form of the exact attachment named in a request body."""
        found, _ = self.exact_attachment(owner, body)
        return _review_display(found)

    def _search_page(self, session: _MailboxSearch, offset: int, pattern: re.Pattern[str]) -> dict[str, Any]:
        deadline = self._clock() + _SEARCH_BUDGET
        replies, processed, incomplete = [], 0, 0

        def current() -> bool:
            return self._current(session)

        _require_authority(current)
        for target in session.targets[offset : offset + _MAILBOX_PAGE]:
            if processed and self._clock() >= deadline:
                break
            processed += 1
            _require_authority(current)
            try:
                subject, digest, found, scans, partial = self._mail.search_attachment_message(
                    target,
                    pattern,
                    current,
                    lambda: self._clock() < deadline,
                )
            except AttachmentRefused as error:
                if str(error) == "attachment_permission_changed":
                    raise
                subject, digest, found, scans, partial = "", "", [], [], True
            if found or scans:
                replies.append(
                    {
                        "source_id": target.source_id,
                        "body_version": target.body_version,
                        "message_sha256": digest,
                        "subject": subject,
                        "parts": found,
                        "scans": scans,
                    }
                )
            incomplete += int(partial)
        _require_authority(current)
        next_offset = offset + processed
        return {
            "ticket": session.token,
            "messages": replies,
            "processed": processed,
            "incomplete": incomplete,
            "next_offset": next_offset if next_offset < len(session.targets) else None,
        }


def search_mailbox_snapshot(
    raw: bytes,
    pattern: re.Pattern[str],
    current_authority: Callable[[], bool],
    before_deadline: Callable[[], bool],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Only decode text under explicit mailbox search. No OCR image bytes leave this operation."""
    root = _message(raw)
    choices, blocked = _list_mime_parts(root)
    message_digest = hashlib.sha256(raw).hexdigest()
    found: list[dict[str, Any]] = []
    scans: list[dict[str, Any]] = []
    partial = bool(blocked)
    for path, _ in choices:
        _require_authority(current_authority)
        if not before_deadline():
            partial = True
            break
        try:
            selected = _review(_part_from_root(root, path), SelectedAttachment(message_digest, path), current_authority)
        except AttachmentRefused as error:
            if str(error) == "attachment_permission_changed":
                raise
            partial = True
            continue
        except (LookupError, RecursionError, TypeError, ValueError):
            partial = True
            continue
        preview = _search_reviewed(selected, pattern)
        partial = partial or preview["limited"] or preview["status"] != "extracted"
        if selected.ocr_bytes is not None and not preview["matches"] and len(scans) < _MAILBOX_HITS_PER_MESSAGE:
            scans.append(preview)
        if preview["matches"]:
            if len(found) >= _MAILBOX_HITS_PER_MESSAGE:
                partial = True
                break
            found.append(preview)
    _require_authority(current_authority)
    return found, scans, partial


AttachmentQuestion = Callable[[ReviewedAttachment, str, Callable[[], bool]], dict[str, Any]]


class SelectedMailReviewPort:
    """Signed, owner-only API adapter for separately enabled local review."""

    def __init__(
        self,
        mail: ChosenMailReader,
        body_scope: str,
        attachment_scope: str,
        grant_id: Callable[[str], str | None],
        retain_granted: Callable[[dict[str, str]], set[str]],
        clock: Callable[[], float] = time.monotonic,
        *,
        answer: AttachmentQuestion | None = None,
    ) -> None:
        self._answer = answer
        self._active = ActiveAttachmentReview(mail, clock)
        self._mailbox_search = ActiveMailboxAttachmentSearch(mail, clock)
        self._mail = mail
        self._body, self._attachment = body_scope, attachment_scope
        self._grant_id, self._retain = grant_id, retain_granted

    def answer_available(self) -> bool:
        """Report whether a reviewed answer is available to deliver."""
        return self._answer is not None

    def available(self, owner_current: Callable[[], bool]) -> bool:
        """Report whether the attachment answer service is available while the owner still has authority."""
        try:
            current = bind_review_authority(self._body, self._attachment, self._grant_id, self._retain, owner_current)
            return self._mail.attachment_review_available(current)
        except AttachmentRefused:
            return False

    def may_deliver(self, owner: str, ticket: str) -> bool:
        """Report whether either the active or the search ticket may deliver to this owner."""
        return self._active.may_deliver(owner, ticket) or self._mailbox_search.may_deliver(owner, ticket)

    def _mailbox_request(self, operation: str, owner: str, body: dict[str, Any], owner_current: Callable[[], bool]) -> dict[str, Any]:
        if operation == "mailbox_begin":
            if body.get("confirm_indexed_mailbox") is not True:
                raise CoreError("invalid_request")
            authority = bind_review_authority(self._body, self._attachment, self._grant_id, self._retain, owner_current)
            return self._mailbox_search.begin(owner, body["query"], authority)
        if operation == "mailbox_close":
            self._mailbox_search.close(owner, body["ticket"])
            return {"closed": True}
        if operation == "mailbox_page":
            return self._mailbox_search.page(owner, body["ticket"], body["offset"], body["query"])
        if operation == "mailbox_inspect":
            return self._mailbox_search.inspect(owner, body)
        if operation == "mailbox_scan":
            selected, current = self._mailbox_search.exact_attachment(owner, body)
            result = _scan_input(selected, body["ticket"], body.get("page"))
            _require_authority(current)
            return result
        if operation == "mailbox_ask":
            if self._answer is None:
                raise CoreError("not_found")
            selected, current = self._mailbox_search.exact_attachment(owner, body)
            result = self._answer(selected, body["question"], current)
            _require_authority(current)
            return {"ticket": body["ticket"], "answer": result}
        raise CoreError("invalid_request")

    def request(self, operation: str, owner: str, body: dict[str, Any], owner_current: Callable[[], bool]) -> dict[str, Any]:
        """Dispatch an attachment review operation for the owner and return its result, checking authority first."""
        try:
            _require_authority(owner_current)
            if operation.startswith("mailbox_"):
                return self._mailbox_request(operation, owner, body, owner_current)
            if operation == "begin":
                authority = bind_review_authority(self._body, self._attachment, self._grant_id, self._retain, owner_current)
                return self._active.begin(owner, body["source_id"], body["expected_body"], authority)
            if operation == "close":
                self._active.close(owner, body["ticket"])
                return {"closed": True}
            if operation == "search":
                return self._active.search(owner, body["ticket"], tuple(tuple(part) for part in body["paths"]), body["query"])
            if operation not in {"inspect", "scan"}:
                raise CoreError("invalid_request")
            selected = self._active.inspect(owner, body["ticket"], tuple(body["path"]))
            _require_authority(owner_current)
            if operation == "scan":
                return _scan_input(selected, body["ticket"], body.get("page"))
            return _review_display(selected)
        except AttachmentRefused as error:
            code = {
                "attachment_permission_changed": "source_denied",
                "attachment_message_changed": "conflict",
                "attachment_selection_invalid": "not_found",
            }.get(str(error), "invalid_request")
            raise CoreError(code) from None


def _review_display(selected: ReviewedAttachment) -> dict[str, Any]:
    # The reviewed label is inert, and only bounded published text leaves the private worker.
    state = selected.status
    if state not in {"extracted", "partial_document_parts", "partial_ocr_required", "ocr_required"}:
        state = "unavailable"
    text = selected.extracted.text if selected.extracted is not None and state != "unavailable" else ""
    reply: dict[str, Any] = {"status": state, "name": selected.name, "text": text[:REVIEW_DISPLAY_CHARS], "truncated": len(text) > REVIEW_DISPLAY_CHARS}
    if selected.scan_pages and state in {"partial_ocr_required", "ocr_required"}:
        reply["scan_pages"] = list(selected.scan_pages)
    return reply


def _location(selected: ReviewedAttachment, text: str, position: int) -> dict[str, Any]:
    """The format's own locator for one character of the text read: a row and cell, a paragraph, a sheet and cell, or a slide."""
    if (delimiter := _DELIMITERS.get(selected.format)) is not None:
        row, cell = delimited_location(text, delimiter, position)
        return {"row": row, "cell": cell}
    places = selected.extracted.places if selected.extracted is not None else ()
    found = bisect_right(places, position, key=lambda place: place[0])
    if not found:
        return {}
    _, kind, number, cell = places[found - 1]
    return {kind: number, "cell": cell} if cell else {kind: number}


def _search_reviewed(selected: ReviewedAttachment, pattern: re.Pattern[str]) -> dict[str, Any]:
    preview = _review_display(selected)
    snippets: list[dict[str, Any]] = []
    limited = preview["truncated"]
    page_starts = selected.extracted.pages if selected.extracted is not None and selected.format == ".pdf" else ()
    offset = 0
    for row, raw in enumerate(preview["text"].splitlines(keepends=True), 1):
        line = raw.rstrip("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
        if (match := pattern.search(line)) is not None:
            if len(snippets) >= _SEARCH_HITS:
                limited = True
                break
            lo, hi = max(0, match.start() - _SEARCH_CONTEXT), min(len(line), match.end() + _SEARCH_CONTEXT)
            snippet = {"line": row, "text": line[lo:hi], "clipped": lo != 0 or hi != len(line)}
            if page_starts:
                snippet["page"] = bisect_right(page_starts, offset + match.start())
            snippet.update(_location(selected, preview["text"], offset + match.start()))
            snippets.append(snippet)
        offset += len(raw)
    return {"path": list(selected.selection.part), "name": selected.name, "status": preview["status"], "matches": snippets, "limited": limited}


def _scan_input(selected: ReviewedAttachment, ticket: str, requested_page: object) -> dict[str, Any]:
    """Return one explicitly requested OCR input to the local UI, never to the model or index."""
    data = selected.ocr_bytes
    if data is None or len(data) > MAX_BYTES or selected.status not in {"partial_ocr_required", "ocr_required"}:
        raise CoreError("not_found")
    if selected.format == ".pdf":
        if type(requested_page) is not int or requested_page not in selected.scan_pages:
            raise CoreError("invalid_request")
    elif selected.format not in _IMAGE_TYPES or requested_page is not None:
        raise CoreError("invalid_request")
    return {
        "format": selected.format,
        "page": requested_page,
        "ticket": ticket,
        "path": list(selected.selection.part),
        "payload_digest": selected.body_sha256,
        "scan_bytes": base64.b64encode(data).decode("ascii"),
    }


def _require_authority(current: Callable[[], bool]) -> None:
    if not current():
        raise AttachmentRefused("attachment_permission_changed")


def _selection_ok(selection: SelectedAttachment) -> bool:
    return (
        bool(_SHA256.fullmatch(selection.message_sha256))
        and len(selection.part) <= _MAX_DEPTH
        and all(type(index) is int and 0 <= index < _MAX_PARTS for index in selection.part)
    )


def _message(snapshot: bytes) -> EmailMessage:
    if not snapshot or len(snapshot) > MAX_REVIEW_MESSAGE_BYTES or snapshot.count(b"\n") > _MAX_LINES:
        raise AttachmentRefused("attachment_message_oversized")
    if sum(1 for _ in islice(_DELIMITER_CANDIDATE.finditer(snapshot), _MAX_PARTS + 1)) > _MAX_PARTS:
        raise AttachmentRefused("attachment_mime_part_budget")
    try:
        root = cast("EmailMessage", BytesParser(policy=policy.default).parsebytes(snapshot))
    except (ValueError, RecursionError, UnicodeError):
        raise AttachmentRefused("attachment_mime_invalid") from None
    return root


_MESSAGE_TEXT_BYTES = 12_000
_MESSAGE_SUBJECT_BYTES = 256
_CONTROL_BYTES = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _selected_header(root: EmailMessage, name: str, limit: int) -> str | None:
    """Return one bounded, inert header value; malformed, repeated and control-bearing headers are not trusted."""
    try:
        headers = root.get_all(name, [])
        if len(headers) != 1 or getattr(headers[0], "defects", False):
            return None
        text = str(headers[0]).strip()
        if not text or len(text.encode("utf-8")) > limit or any(unicodedata.category(char).startswith("C") for char in text):
            return None
        return text
    except (ValueError, UnicodeError, IndexError):
        return None


def _selected_subject(root: EmailMessage) -> str | None:
    return _selected_header(root, "Subject", _MESSAGE_SUBJECT_BYTES)


def _selected_sender(root: EmailMessage) -> str | None:
    return _selected_header(root, "From", 320)


def _selected_date(root: EmailMessage) -> str | None:
    raw = _selected_header(root, "Date", 64)
    if raw is None:
        return None
    try:
        parsed = parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).replace(microsecond=0).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def read_plain_exported_message(raw: bytes, *, include_subject: bool = False, html_fallback: bool = False) -> dict[str, Any]:
    """Read the exact primary plain body, with an optional inert label for a selected mail preview."""
    root = _message(raw)
    if root.get_content_maintype() == "message" or root.get_content_disposition() == "attachment" or root.get_filename():
        raise AttachmentRefused("message_plain_text_unavailable")
    html_only = html_fallback and root.get_body(preferencelist=("plain",)) is None
    text = _html_body_text(root) if html_only else _plain_body_text(root)
    result = {"status": "message_read", "snapshot": hashlib.sha256(raw).hexdigest(), "text": text}
    if include_subject:
        subject, sender, date = _selected_subject(root), _selected_sender(root), _selected_date(root)
        if subject is not None:
            result["subject"] = subject
        if sender is not None:
            result["sender"] = sender
        if date is not None:
            result["date"] = date
    return result


_HIDDEN_TAGS = frozenset({"script", "style", "head", "title", "noscript", "template", "svg"})
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})
_BREAK_TAGS = frozenset({"br", "p", "div", "li", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6"})
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


class _Text(HTMLParser):
    """Visible words only. Nothing is fetched, run or followed; links and images contribute no text of their own."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._hidden: list[str] = []  # the open tags from the first hidden element inwards

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Break the line at a block, and start leaving words out at a hidden element."""
        if tag in _BREAK_TAGS:
            self.out.append("\n")
        elif tag == "td":
            self.out.append(" ")
        if tag in _VOID_TAGS:
            return
        hidden = tag in _HIDDEN_TAGS or any(name == "hidden" or (name == "style" and _HIDDEN_STYLE.search(value or "")) for name, value in attrs)
        if self._hidden or hidden:
            self._hidden.append(tag)

    def handle_endtag(self, tag: str) -> None:
        """End the line of a block, and the hidden stretch with its element."""
        if tag in self._hidden:
            del self._hidden[len(self._hidden) - 1 - self._hidden[::-1].index(tag) :]
        if tag in _BREAK_TAGS:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        """Keep visible words."""
        if not self._hidden:
            self.out.append(data)


def html_text(html: str) -> str:
    """The readable text of an HTML body, one line per block."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.out).split("\n"))
    return "\n".join(line for line in lines if line)


def _html_body_text(root: EmailMessage) -> str:
    """The primary HTML body as inert text, under the same bounds as a plain body."""
    part = root.get_body(preferencelist=("html",))
    if part is None or part.get_content_type() != "text/html" or part.get_content_disposition() == "attachment" or part.get_filename() or part.defects:
        raise AttachmentRefused("message_plain_text_unavailable")
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes) or part.defects or not 1 <= len(payload) <= MAX_REVIEW_MESSAGE_BYTES:
        raise AttachmentRefused("message_plain_text_unavailable")
    try:
        text = html_text(payload.decode(part.get_content_charset() or "utf-8", errors="strict"))
    except (LookupError, UnicodeError, AssertionError):
        raise AttachmentRefused("message_plain_text_unavailable") from None
    text = _CONTROL_BYTES.sub(" ", text)
    if not text.strip() or len(text.encode("utf-8")) > _MESSAGE_TEXT_BYTES:
        raise AttachmentRefused("message_plain_text_unavailable")
    return text


def _plain_body_text(root: EmailMessage) -> str:
    """The primary plain body decoded strictly; refused when it is not a plain, bounded, decodable, control-free text."""
    part = root.get_body(preferencelist=("plain",))
    if part is None or part.get_content_type() != "text/plain" or part.get_content_disposition() == "attachment" or part.get_filename() or part.defects:
        raise AttachmentRefused("message_plain_text_unavailable")
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes) or part.defects or not 1 <= len(payload) <= _MESSAGE_TEXT_BYTES:
        raise AttachmentRefused("message_plain_text_unavailable")
    # Decode strictly rather than silently replacing undecodable bytes with different words.
    try:
        text = payload.decode(part.get_content_charset() or "ascii", errors="strict")
    except (LookupError, UnicodeError):
        raise AttachmentRefused("message_plain_text_unavailable") from None
    if not text.strip() or len(text.encode("utf-8")) > _MESSAGE_TEXT_BYTES or _CONTROL_BYTES.search(text):
        raise AttachmentRefused("message_plain_text_unavailable")
    return text


def attachment_only_message(raw: bytes) -> dict[str, Any]:
    """Bind the owner to this MIME original without rendering its unreadable or HTML body."""
    root = _message(raw)
    choices, _ = _list_mime_parts(root)
    if root.get_content_maintype() != "multipart" or not any(path for path, _ in choices):
        raise AttachmentRefused("message_plain_text_unavailable")
    result = {"snapshot": hashlib.sha256(raw).hexdigest(), "text": ""}
    for key, value in (("subject", _selected_subject(root)), ("sender", _selected_sender(root)), ("date", _selected_date(root))):
        if value is not None:
            result[key] = value
    return result


def list_selected_attachments(snapshot: bytes) -> tuple[list[tuple[tuple[int, ...], str]], int]:
    """List inert labels only, without decoding attachment data or reading any other file."""
    return _list_mime_parts(_message(snapshot))


def _list_mime_parts(root: EmailMessage) -> tuple[list[tuple[tuple[int, ...], str]], int]:
    pending: list[tuple[tuple[int, ...], EmailMessage]] = [((), root)]
    reviewed = blocked = inspected = 0
    choices: list[tuple[tuple[int, ...], str]] = []
    while pending:
        path, part = pending.pop()
        inspected += 1
        if inspected > _MAX_PARTS or len(path) > _MAX_DEPTH:
            raise AttachmentRefused("attachment_mime_part_budget")
        if part.defects:
            raise AttachmentRefused("attachment_mime_invalid")
        if part.get_content_maintype() == "multipart":
            children = part.get_payload()
            if not isinstance(children, list) or len(children) > _MAX_PARTS:
                raise AttachmentRefused("attachment_mime_part_budget")
            pending.extend(((*path, i), cast("EmailMessage", child)) for i, child in reversed(list(enumerate(children))))
        elif part.get_content_disposition() == "attachment":
            reviewed += 1
            try:
                choices.append((path, _name(part)))
            except AttachmentRefused:
                blocked += 1
    if not (len(choices) + blocked == reviewed):
        raise RuntimeError("invariant violated")
    return choices, blocked


def _part(snapshot: bytes, index_path: tuple[int, ...]) -> EmailMessage:
    current = _message(snapshot)
    return _part_from_root(current, index_path)


def _part_from_root(current: EmailMessage, index_path: tuple[int, ...]) -> EmailMessage:
    for index in index_path:
        if current.defects or current.get_content_maintype() != "multipart":
            raise AttachmentRefused("attachment_mime_invalid")
        children = current.get_payload()
        if not isinstance(children, list) or len(children) > _MAX_PARTS or index >= len(children):
            raise AttachmentRefused("attachment_part_unavailable")
        current = cast("EmailMessage", children[index])
    if current.defects or current.is_multipart() or current.get_content_disposition() != "attachment":
        raise AttachmentRefused("attachment_part_unavailable")
    return current


def _name(part: EmailMessage) -> str:
    name = part.get_filename()
    if not isinstance(name, str) or not name.strip() or len(name) > _MAX_NAME or name in (".", "..") or _NAME_CONTROLS.search(name):
        raise AttachmentRefused("attachment_name_invalid")
    return name


def _payload(part: EmailMessage) -> bytes:
    # Base64 is checked strictly. Email's usual forgiving decode can accept invalid
    # embedded bytes or accumulate errors after decoding; never pass that to parsers.
    encoding = str(part.get("Content-Transfer-Encoding", "7bit")).strip().casefold()
    if len(part.get_all("Content-Transfer-Encoding", [])) > 1:
        raise AttachmentRefused("attachment_transfer_unknown")
    data: object
    if encoding == "base64":
        raw = part.get_payload(decode=False)
        if not isinstance(raw, str):
            raise AttachmentRefused("attachment_mime_invalid")
        try:
            data = base64.b64decode("".join(raw.strip().split()).encode("ascii"), validate=True)
        except (ValueError, UnicodeError, binascii.Error):
            raise AttachmentRefused("attachment_mime_invalid") from None
    elif encoding in ("7bit", "8bit", "binary", "quoted-printable"):
        data = part.get_payload(decode=True)
    else:
        raise AttachmentRefused("attachment_transfer_unknown")
    if not isinstance(data, bytes) or not data:
        raise AttachmentRefused("attachment_mime_invalid")
    if len(data) > MAX_BYTES:
        raise AttachmentRefused("attachment_oversized")
    return data


def _extract(suffix: str, data: bytes) -> Extracted:
    """The one door to a parser: the safety check runs first, always."""
    if (unsafe := attachment_check.refusal(suffix, data)) is not None:
        raise ExtractionError("encrypted" if unsafe == attachment_check.LOCKED else unsafe)
    if suffix in BINARY_FORMATS:
        return extract_binary(suffix, data)
    return EXTRACTORS[suffix].extract(data)


def _matches_attachment_image(suffix: str, declared: str, data: bytes) -> bool:
    if _IMAGE_TYPES.get(suffix) != declared:
        return False
    if suffix != ".heic":
        return data.startswith(_IMAGE_SIGNATURES[suffix])
    # A bounded HEIC still-image ftyp box is an admission check, not a decoded image.
    if len(data) < _HEIC_HEADER_BYTES or data[4:8] != b"ftyp":
        return False
    length = int.from_bytes(data[:4], "big")
    if not _HEIC_HEADER_BYTES <= length <= min(len(data), _HEIC_FILE_TYPE_LIMIT) or length % 4:
        return False
    brands = {data[8:12], *(data[i : i + 4] for i in range(_HEIC_HEADER_BYTES, length, 4))}
    return bool(brands & _HEIC_STILL_BRANDS) and not brands & _HEIC_SEQUENCE_BRANDS


def _review(part: EmailMessage, selection: SelectedAttachment, current: Callable[[], bool]) -> ReviewedAttachment:
    name = _name(part)
    suffix = PurePosixPath(name).suffix.casefold()
    declared, expected = part.get_content_type(), _ATTACHMENT_FORMATS.get(suffix)
    if len(part.get_all("Content-Type", [])) != 1 or len(part.get_all("Content-Disposition", [])) != 1:
        raise AttachmentRefused("attachment_mime_invalid")
    image = suffix in _IMAGE_TYPES
    if not image and (expected is None or declared not in (expected, "application/octet-stream")):
        raise AttachmentRefused("attachment_unsupported_format")
    _require_authority(current)
    data = _payload(part)
    digest = hashlib.sha256(data).hexdigest()
    status, extracted = "extracted", None
    scan_pages: tuple[int, ...] = ()
    if image:
        if not _matches_attachment_image(suffix, declared, data):
            raise AttachmentRefused("attachment_unsupported_format")
        status = "ocr_required"  # this package does not manufacture text or confidence from pixels
    else:
        try:
            extracted = _extract(suffix, data)
            if extracted.review_pages:
                status, scan_pages = "partial_ocr_required", extracted.review_pages
            elif extracted.unread_document_parts:
                status = "partial_document_parts"
        except ExtractionError as error:
            status, scan_pages = error.reason, error.review_pages
    _require_authority(current)
    ocr_bytes = data if image or (suffix == ".pdf" and scan_pages) else None
    return ReviewedAttachment(selection, digest, name, suffix, status, extracted, ocr_bytes, scan_pages)


def review_selected_attachment(
    selection: SelectedAttachment,
    *,
    read_message_snapshot: Callable[[], bytes],
    current_authority: Callable[[], bool],
) -> ReviewedAttachment:
    """Prepare one attachment in quarantine; no result is returned from changed bytes or lost authority."""
    if not _selection_ok(selection):
        raise AttachmentRefused("attachment_selection_invalid")
    _require_authority(current_authority)
    try:
        raw = read_message_snapshot()
    except OSError:
        raise AttachmentRefused("attachment_message_unavailable") from None
    _require_authority(current_authority)
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_REVIEW_MESSAGE_BYTES:
        raise AttachmentRefused("attachment_message_oversized")
    if hashlib.sha256(raw).hexdigest() != selection.message_sha256:
        raise AttachmentRefused("attachment_message_changed")
    try:
        return _review(_part(raw, selection.part), selection, current_authority)
    except (LookupError, RecursionError, TypeError, ValueError):
        raise AttachmentRefused("attachment_mime_invalid") from None


MAX_READ_ATTACHMENTS = 5
_UNREAD_KINDS = {"attachment_unsupported_format": "a_kind_atlas_does_not_open", "attachment_oversized": "too_large"}


def read_attachments(raw: bytes, room: int, current_authority: Callable[[], bool]) -> tuple[str, list[tuple[str, str]]]:
    """The words of the files attached to one message, for the local model, and the files that were not opened as (name, reason). Each file goes through
    the safety check and the separate parser process. Pictures carry no words here and are passed over. Nothing is written."""
    words: list[str] = []
    unopened: list[tuple[str, str]] = []
    try:
        choices, blocked = list_selected_attachments(raw)
    except AttachmentRefused:
        return "", []
    if blocked:
        unopened.append(("", "unsafe_name"))
    digest = hashlib.sha256(raw).hexdigest()
    for path, name in choices[:MAX_READ_ATTACHMENTS]:
        if PurePosixPath(name).suffix.casefold() in _IMAGE_TYPES:
            continue
        try:
            found = review_selected_attachment(SelectedAttachment(digest, path), read_message_snapshot=lambda: raw, current_authority=current_authority)
        except AttachmentRefused as error:
            unopened.append((name, _UNREAD_KINDS.get(str(error), "damaged")))
            continue
        if found.extracted is None:
            unopened.append((name, found.status))
        elif room > 0:
            text = f"Attachment {name}:\n{found.extracted.text}"[:room]
            words.append(text)
            room -= len(text)
    unopened += [(name, "too_many_files") for _path, name in choices[MAX_READ_ATTACHMENTS:]]
    return "\n\n".join(words), unopened
