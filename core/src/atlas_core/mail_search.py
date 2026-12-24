"""Search, sort and filter the owner's mail, including the text inside attachments.

Works on messages the owner has granted: each message is its stored fields (id, sender, date, subject, body) plus its raw
RFC 822 bytes when attachment search is granted. Nothing here opens a mailbox by itself; the caller passes the bytes it
was allowed to read. Attachment text is kept only in an encrypted index (AES-256-GCM, one file per message, bound to the
message id), keyed by the owner's key from the platform key store. A changed message is read again; a removed one is dropped on the next
index run. An attachment that cannot be read is reported as "not searched" with a reason, never silently skipped.

Query: words are ANDed; "a phrase" must match exactly; -word excludes. Matching is whole-word and case-insensitive.
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import email.utils
import hashlib
import io
import json
import os
import re
import secrets
import tempfile
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from defusedxml import ElementTree

MAX_QUERY_CHARS = 300
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_DOCX_XML_BYTES = 50 * 1024 * 1024
MAX_LINES_PER_ATTACHMENT = 2000
MAX_HITS = 200
KEY_BYTES = 32
NONCE_BYTES = 12
MAGIC = b"ATMX1"
SORTS = ("date", "sender", "subject")
TEXT_TYPES = ("text/plain", "text/csv", "text/markdown")
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_TYPE = "application/pdf"


class MailSearchError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------- query ----------


@dataclass(frozen=True)
class Query:
    words: tuple[str, ...]
    excluded: tuple[str, ...]

    def patterns(self, terms: Iterable[str]) -> list[re.Pattern[str]]:
        return [re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", re.IGNORECASE) for t in terms]


def parse_query(text: str) -> Query:
    if not isinstance(text, str) or not text.strip():
        raise MailSearchError("empty_query")
    if len(text) > MAX_QUERY_CHARS:
        raise MailSearchError("query_too_long")
    words: list[str] = []
    excluded: list[str] = []
    for match in re.finditer(r'(-?)(?:"([^"]+)"|(\S+))', text):
        negative, phrase, word = match.group(1) == "-", match.group(2), match.group(3)
        term = (phrase if phrase is not None else word).strip()
        if not term or term == "-":
            continue
        (excluded if negative else words).append(term)
    if not words and not excluded:
        raise MailSearchError("empty_query")
    if not words:
        raise MailSearchError("only_exclusions")
    return Query(tuple(words), tuple(excluded))


def _matches(query: Query, text: str) -> bool:
    return all(p.search(text) for p in query.patterns(query.words)) and not any(p.search(text) for p in query.patterns(query.excluded))


# ---------- attachments ----------


@dataclass
class Attachment:
    name: str
    status: str  # "searched" or "not_searched"
    reason: str = ""
    lines: list[str] = field(default_factory=list)


def _docx_lines(payload: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise MailSearchError("too_large_inside")
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    out = []
    for para in root.iter(f"{ns}p"):
        text = "".join(node.text or "" for node in para.iter(f"{ns}t"))
        if text.strip():
            out.append(text.strip())
    return out


def _pdf_lines(payload: bytes) -> list[str]:
    try:
        import pypdf
    except ImportError:
        raise MailSearchError("pdf_parser_not_installed") from None
    try:
        reader = pypdf.PdfReader(io.BytesIO(payload))
        out: list[str] = []
        for page in reader.pages:
            out.extend(line for line in (page.extract_text() or "").splitlines() if line.strip())
    except Exception:  # noqa: BLE001  (a broken or hostile PDF is reported as unreadable; its error text is never returned)
        raise MailSearchError("unreadable") from None
    return out


def extract(raw: bytes) -> list[Attachment]:
    """Every attachment of one message: its text where it can be read, or the reason it was not searched."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    result: list[Attachment] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        disposition = part.get_content_disposition()
        ctype = part.get_content_type()
        if disposition != "attachment" and ctype in ("text/plain", "text/html"):
            continue  # the body, already searched as body text
        name = part.get_filename() or "(unnamed)"
        decoded = part.get_payload(decode=True)
        payload = decoded if isinstance(decoded, bytes) else b""
        if len(payload) > MAX_ATTACHMENT_BYTES:
            result.append(Attachment(name, "not_searched", "too_large"))
            continue
        try:
            if ctype in TEXT_TYPES:
                text = payload.decode(part.get_content_charset() or "utf-8", errors="strict")
                lines = [line for line in text.splitlines() if line.strip()]
            elif ctype == DOCX_TYPE:
                lines = _docx_lines(payload)
            elif ctype == PDF_TYPE:
                lines = _pdf_lines(payload)
            else:
                result.append(Attachment(name, "not_searched", "format_not_supported"))
                continue
        except MailSearchError as error:
            result.append(Attachment(name, "not_searched", error.code))
            continue
        except (UnicodeDecodeError, LookupError, zipfile.BadZipFile, KeyError, ValueError, ElementTree.ParseError):  # LookupError: an unknown charset
            result.append(Attachment(name, "not_searched", "unreadable"))
            continue
        if len(lines) > MAX_LINES_PER_ATTACHMENT:
            lines = lines[:MAX_LINES_PER_ATTACHMENT]
            result.append(Attachment(name, "searched", "first_lines_only", lines))
        else:
            result.append(Attachment(name, "searched", "", lines))
    return result


# ---------- encrypted index ----------


class AttachmentIndex:
    """Attachment text kept encrypted on the owner's machine, one file per message. A file opens only with its own key and its own message."""

    def __init__(self, root: Path, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != KEY_BYTES:
            raise MailSearchError("keychain_unavailable")
        self.root = Path(root)
        self._key = key

    def _path(self, message_id: str) -> Path:
        return self.root / (hashlib.sha256(message_id.encode("utf-8")).hexdigest() + ".idx")

    def _aad(self, message_id: str) -> bytes:
        return hashlib.sha256(message_id.encode("utf-8")).digest()

    def _write(self, message_id: str, record: dict[str, Any]) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        nonce = secrets.token_bytes(NONCE_BYTES)
        sealed = AESGCM(self._key).encrypt(nonce, json.dumps(record).encode("utf-8"), self._aad(message_id))
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".idx-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(MAGIC + nonce + sealed)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path(message_id))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def _read(self, message_id: str) -> dict[str, Any] | None:
        path = self._path(message_id)
        if not path.is_file():
            return None
        blob = path.read_bytes()
        if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + NONCE_BYTES:
            return None
        nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
        try:
            data = json.loads(AESGCM(self._key).decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES :], self._aad(message_id)))
        except (InvalidTag, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def ensure(self, message_id: str, version: str, raw: bytes) -> list[dict[str, Any]]:
        """Attachment entries for a message. Re-reads the message only when its version changed (version = a digest of its bytes)."""
        record = self._read(message_id)
        if record is None or record.get("version") != version:
            record = {"version": version, "attachments": [a.__dict__ for a in extract(raw)]}
            self._write(message_id, record)
        return record["attachments"]

    def forget(self, message_id: str) -> bool:
        path = self._path(message_id)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True

    def clear(self) -> int:
        removed = 0
        if self.root.is_dir():
            for path in self.root.glob("*.idx"):
                path.unlink()
                removed += 1
        return removed


# ---------- one original message ----------


def from_original(message_id: str, raw: bytes) -> dict[str, Any]:
    """The fields `run` searches, from one original message. The sender is only ever the stored From header, never text in the body. A date that
    cannot be read is left empty. `body_read` is False when the message has no plain text that can be decoded: its body is then not searched."""
    try:
        message = email.message_from_bytes(raw, policy=email.policy.default)
        sender, subject = str(message.get("From") or ""), str(message.get("Subject") or "")
        stamp = str(message.get("Date") or "")
    except Exception:  # noqa: BLE001  (hostile headers: the message is reported as unreadable)
        raise MailSearchError("bad_message") from None
    try:
        moment = email.utils.parsedate_to_datetime(stamp)
        date = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
    except (ValueError, TypeError, OverflowError):
        date = ""
    try:
        part = message.get_body(preferencelist=("plain",))
        body = None if part is None or part.get_content_type() != "text/plain" else part.get_content()
    except Exception:  # noqa: BLE001  (an unknown charset or a broken part)
        body = None
    text = body.replace("\r\n", "\n") if isinstance(body, str) else ""
    return {"id": message_id, "sender": sender, "date": date, "subject": subject, "body": text, "body_read": isinstance(body, str), "raw": raw}


# ---------- search, sort, filter ----------


@dataclass(frozen=True)
class Filters:
    since: str | None = None  # ISO date, inclusive
    until: str | None = None  # ISO date, inclusive
    sender: str | None = None  # contains, case-insensitive
    with_attachments: bool = False


def _day(stamp: str) -> str:
    return stamp[:10]


def _has_attachment(raw: bytes) -> bool:
    """True when the message has an attachment part. A body-only message is not an attachment, whatever its raw bytes are; bytes that do not parse are kept."""
    try:
        message = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:  # noqa: BLE001  (a message that cannot be parsed is not dropped by the filter)
        return True
    return any(not part.is_multipart() and (part.get_filename() or part.get_content_disposition() == "attachment") for part in message.walk())


def _passes(message: dict[str, Any], filters: Filters) -> bool:
    day = _day(str(message.get("date") or ""))
    if not day and (filters.since or filters.until):
        return False  # a message with no readable date is in no date range
    if filters.since and day < filters.since:
        return False
    if filters.until and day > filters.until:
        return False
    if filters.sender and filters.sender.lower() not in str(message.get("sender") or "").lower():
        return False
    raw = message.get("raw")
    return not (filters.with_attachments and not (raw and _has_attachment(raw)))


def run(
    messages: Iterable[dict[str, Any]],
    query: str,
    index: AttachmentIndex | None = None,
    *,
    sort: str = "date",
    descending: bool = True,
    filters: Filters = Filters(),  # noqa: B008  (a frozen value object)
) -> dict[str, Any]:
    """Search the messages. Each message: id, sender, date (ISO), subject, body, and optionally raw (bytes) for attachment search."""
    if sort not in SORTS:
        raise MailSearchError("bad_sort")
    parsed = parse_query(query)
    rows = [m for m in messages if _passes(m, filters)]
    if any(not str(m.get("id") or "").strip() for m in rows):
        raise MailSearchError("bad_message")  # every message needs an id: the attachment index is keyed by it
    hits: list[dict[str, Any]] = []
    not_searched: list[dict[str, str]] = []
    for message in rows:
        body_text = f"{message.get('subject') or ''}\n{message.get('sender') or ''}\n{message.get('body') or ''}"
        matched_in: list[str] = []
        if _matches(parsed, body_text):
            matched_in.append("message")
        attachment_hits: list[dict[str, str]] = []
        raw = message.get("raw")
        if raw is not None and index is not None:
            version = hashlib.sha256(raw).hexdigest()
            for entry in index.ensure(str(message["id"]), version, raw):
                if entry["status"] != "searched" or entry["reason"]:
                    # A part that was not searched, or only its first lines, is reported with its reason, never silently.
                    not_searched.append({"message": str(message["id"]), "attachment": entry["name"], "reason": entry["reason"] or "not_searched"})
                if entry["status"] != "searched":
                    continue
                for line in entry["lines"]:
                    if _matches(parsed, line):
                        attachment_hits.append({"attachment": entry["name"], "line": line[:400]})
                        matched_in.append("attachment")
        if matched_in:
            hits.append(
                {
                    "id": message["id"],
                    "sender": message.get("sender") or "",
                    "date": message.get("date") or "",
                    "subject": message.get("subject") or "",
                    "matched_in": sorted(set(matched_in)),
                    "attachment_hits": attachment_hits[:20],
                }
            )
    key = {"date": lambda h: h["date"], "sender": lambda h: h["sender"].lower(), "subject": lambda h: h["subject"].lower()}[sort]
    hits.sort(key=key, reverse=descending)
    return {
        "hits": hits[:MAX_HITS],
        "total": len(hits),
        "truncated": len(hits) > MAX_HITS,
        "not_searched": not_searched,
    }
