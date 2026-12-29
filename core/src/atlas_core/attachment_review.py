"""Live provider-mail attachment review under the single Mail grant.

Every attachment part is reviewed before extraction or display. This module never creates
a mailbox or attachment index and never writes attachment contents to persistent storage.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from itertools import islice
from pathlib import PurePosixPath
from typing import Any, cast

from . import attachment_check
from .document_formats import EXTRACTORS, MAX_BYTES, Extracted, ExtractionError, delimited_location
from .document_worker import BINARY_FORMATS, extract_binary
from .errors import CoreError

MAX_REVIEW_MESSAGE_BYTES = 6_000_000
_MAX_PARTS = 96
_MAX_DEPTH = 8
_MAX_NAME = 160
_MAX_LINES = 90_000
_DELIMITERS = {".csv": ",", ".tsv": "\t"}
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
_DELIMITER_CANDIDATE = re.compile(rb"(?m)^--[^\r\n]{1,200}\r?$")


class AttachmentRefused(Exception):
    """A closed status code, never a MIME parser error containing private data."""


def bind_review_authority(
    body_scope: str,
    attachment_scope: str,
    grant_id: Callable[[str], str | None],
    retain_granted: Callable[[dict[str, str]], set[str]],
    owner_current: Callable[[], bool],
) -> Callable[[], bool]:
    """Freeze the single Mail grant generation (or any explicitly supplied scopes) and verified owner for the entire review."""
    if not owner_current():
        raise AttachmentRefused("attachment_permission_changed")
    scopes = tuple(dict.fromkeys((body_scope, attachment_scope)))
    grants = {scope: grant_id(scope) for scope in scopes}
    if any(value is None for value in grants.values()):
        raise AttachmentRefused("attachment_permission_changed")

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


def read_plain_exported_message(raw: bytes, *, include_subject: bool = False) -> dict[str, Any]:
    """Read the exact primary plain body, with an optional inert label for a selected mail preview."""
    root = _message(raw)
    if root.get_content_maintype() == "message" or root.get_content_disposition() == "attachment" or root.get_filename():
        raise AttachmentRefused("message_plain_text_unavailable")
    text = _plain_body_text(root)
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
    the safety check and the separate parser process. Images are safety-reviewed here but not text-extracted by this path. Nothing is written."""
    words: list[str] = []
    unopened: list[tuple[str, str]] = []
    try:
        choices, blocked = list_selected_attachments(raw)
    except AttachmentRefused:
        return "", []
    if blocked:
        unopened.append(("", "unsafe_name"))
    digest = hashlib.sha256(raw).hexdigest()
    for index, (path, name) in enumerate(choices):
        # Review every part, including images and parts beyond the model-input cap.
        # The cap limits delivery, never whether the safety gate runs.
        try:
            found = review_selected_attachment(SelectedAttachment(digest, path), read_message_snapshot=lambda: raw, current_authority=current_authority)
        except AttachmentRefused as error:
            unopened.append((name, _UNREAD_KINDS.get(str(error), "damaged")))
            continue
        if index >= MAX_READ_ATTACHMENTS:
            unopened.append((name, "too_many_files"))
        elif found.extracted is None:
            unopened.append((name, found.status))
        elif room > 0:
            text = f"Attachment {name}:\n{found.extracted.text}"[:room]
            words.append(text)
            room -= len(text)
    return "\n\n".join(words), unopened
