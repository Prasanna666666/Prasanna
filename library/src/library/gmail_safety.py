"""Fail-closed pre-model inspection for transient Gmail content.

This is a structural/content safety gate, not an antivirus engine. It rejects
unsupported or malformed files, active document features, oversized archives,
and strong prompt-injection indicators. Message bodies remain transient and
untrusted even after passing this gate.
"""

from __future__ import annotations

import json
import re
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from typing import Any

MAX_EMAIL_BYTES = 2_000_000
MAX_ATTACHMENT_BYTES = 25_000_000
MAX_ARCHIVE_MEMBERS = 250
MAX_ARCHIVE_EXPANDED = 100_000_000
MAX_COMPRESSION_RATIO = 100
ASCII_CONTROL_LIMIT = 32
WEBP_HEADER_LENGTH = 12
INJECTION_PATTERNS = (
    re.compile(rb"ignore\s+(all\s+)?previous\s+instructions", re.I),
    re.compile(rb"reveal\s+(the\s+)?(system|developer)\s+prompt", re.I),
    re.compile(rb"send\s+(all\s+)?(passwords|credentials|secrets)", re.I),
    re.compile(rb"exfiltrat(e|ion)", re.I),
    re.compile(rb"you\s+are\s+now\s+the\s+system", re.I),
)
ACTIVE_PDF_MARKERS = (b"/JavaScript", b"/JS", b"/Launch", b"/OpenAction", b"/EmbeddedFile", b"/Encrypt")
MIME_BY_SUFFIX = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
TEXT_TYPES = {"text/plain", "text/csv", "text/markdown"}
OOXML_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _has_injection(data: bytes) -> bool:
    return any(pattern.search(data) for pattern in INJECTION_PATTERNS)


def _inspect_ooxml(data: bytes, mime_type: str) -> bool:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            valid = bool(infos) and len(infos) <= MAX_ARCHIVE_MEMBERS
            valid = valid and sum(item.file_size for item in infos) <= MAX_ARCHIVE_EXPANDED
            for item in infos:
                name = item.filename.replace("\\", "/")
                path = PurePosixPath(name)
                lower = name.lower()
                if path.is_absolute() or ".." in path.parts:
                    valid = False
                if item.file_size and item.compress_size == 0:
                    valid = False
                if item.compress_size and item.file_size / item.compress_size > MAX_COMPRESSION_RATIO:
                    valid = False
                if any(part in lower for part in ("vbaproject.bin", "embeddings/", "activex/")):
                    valid = False
                if lower.endswith((".xml", ".rels")):
                    raw = archive.read(item)
                    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper() or _has_injection(raw):
                        valid = False
                    if lower.endswith(".rels") and b'targetmode="external"' in raw.lower():
                        valid = False
                if not valid:
                    break
            names = {item.filename.lower() for item in infos}
            required = "word/document.xml" if mime_type.endswith(".wordprocessingml.document") else "xl/workbook.xml"
            return valid and required in names
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError):
        return False


def _inspect_text(content: bytes) -> bool:
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    controls = any(ord(char) < ASCII_CONTROL_LIMIT and char not in "\t\n\r\f" for char in decoded)
    return not controls and not decoded.startswith("%PDF-") and not _has_injection(decoded.encode("utf-8"))


def _inspect_payload(content: bytes, mime_type: str) -> bool:
    if mime_type in TEXT_TYPES:
        return _inspect_text(content)
    if mime_type == "application/pdf":
        lowered = content.lower()
        return content.startswith(b"%PDF-") and not any(marker.lower() in lowered for marker in ACTIVE_PDF_MARKERS)
    if mime_type in OOXML_TYPES:
        return content.startswith(b"PK\x03\x04") and _inspect_ooxml(content, mime_type)
    signatures = {
        "image/png": b"\x89PNG\r\n\x1a\n",
        "image/jpeg": b"\xff\xd8\xff",
    }
    if mime_type == "image/webp":
        return len(content) >= WEBP_HEADER_LENGTH and content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    signature = signatures.get(mime_type)
    return bool(signature and content.startswith(signature))


def inspect_email(content: bytes) -> bool:
    if not content or len(content) > MAX_EMAIL_BYTES or _has_injection(content):
        return False
    try:
        payload = json.loads(content)
    except (UnicodeDecodeError, ValueError):
        return False
    if not isinstance(payload, dict) or not isinstance(payload.get("headers"), dict):
        return False
    parts = payload.get("text_parts", [])
    refs = payload.get("attachment_refs", [])
    if not isinstance(parts, list) or not isinstance(refs, list):
        return False
    if any(not isinstance(part, str) or len(part) > MAX_EMAIL_BYTES for part in parts):
        return False
    return not any(_has_injection(part.encode("utf-8", "replace")) for part in parts)


def inspect_attachment(content: bytes, metadata: dict[str, Any]) -> bool:
    if not content or len(content) > MAX_ATTACHMENT_BYTES or _has_injection(content):
        return False
    filename = str(metadata.get("filename") or "").lower()
    mime_type = str(metadata.get("mime_type") or "").lower().split(";", 1)[0].strip()
    suffix = PurePosixPath(filename).suffix
    if not suffix or MIME_BY_SUFFIX.get(suffix) != mime_type:
        return False
    return _inspect_payload(content, mime_type)


def safety_check(kind: str, content: bytes, metadata: dict[str, Any]) -> bool:
    """Callable supplied to GmailReadOnlyClient; unknown content types always fail closed."""
    if kind == "email":
        return inspect_email(content)
    if kind == "attachment":
        return inspect_attachment(content, metadata)
    return False
