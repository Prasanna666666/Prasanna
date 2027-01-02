"""Private, one-shot attachment preview for the native file chooser. Input is bytes, not a path."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from typing import Any, BinaryIO, TextIO

from .attachment_review import (
    MAX_REVIEW_MESSAGE_BYTES,
    AttachmentRefused,
    SelectedAttachment,
    list_selected_attachments,
    read_plain_exported_message,
    review_selected_attachment,
)
from .document_formats import MAX_BYTES, ExtractionError
from .document_worker import BINARY_FORMATS, extract_binary

_DOCUMENT_REVIEW_BYTES = 12_000
_RENDER_CHARS = 100_000
_DOCUMENT_ARGUMENTS = 2
_PREVIEW_ARGUMENTS = 3
_PATH = re.compile(r"(?:[0-9]{1,2}(?:[.][0-9]{1,2}){0,7})?\Z")


def _list(raw: bytes) -> dict[str, Any]:
    choices, blocked = list_selected_attachments(raw)
    return {
        "status": "listed",
        "snapshot": hashlib.sha256(raw).hexdigest(),
        "choices": [{"path": ".".join(map(str, path)), "name": name} for path, name in choices],
        "blocked": blocked,
    }


def _preview(raw: bytes, digest: str, supplied: str) -> dict[str, Any]:
    if not _PATH.fullmatch(supplied):
        raise AttachmentRefused("attachment_selection_invalid")
    path = tuple(map(int, supplied.split("."))) if supplied else ()
    selected = SelectedAttachment(digest, path)
    result = review_selected_attachment(selected, read_message_snapshot=lambda: raw, current_authority=lambda: True)
    text = result.extracted.text if result.extracted is not None else ""
    return {
        "status": result.status,
        "snapshot": digest,
        "path": supplied,
        "evidence": result.evidence_id,
        "payload_digest": result.body_sha256,
        "name": result.name,
        "text": text[:_RENDER_CHARS],
        "more_text": len(text) > _RENDER_CHARS,
        "scan_pages": list(result.scan_pages),
        "scan_bytes": base64.b64encode(result.ocr_bytes).decode("ascii") if result.ocr_bytes else None,
        "format": result.format,
    }


def _document(raw: bytes, suffix: str) -> dict[str, Any]:
    """Preview only owner-selected snapshot bytes, using the same isolated parser as the legacy Library."""
    if suffix not in BINARY_FORMATS or len(raw) > MAX_BYTES:
        return {"status": "refused", "reason": "oversized" if len(raw) > MAX_BYTES else "unsupported_format"}
    try:
        extracted = extract_binary(suffix, raw)
    except ExtractionError as error:
        return {"status": "refused", "reason": error.reason, "scan_pages": list(error.review_pages)}
    preview = extracted.text.encode("utf-8")[:_DOCUMENT_REVIEW_BYTES].decode("utf-8", errors="ignore")
    if not preview.strip():
        return {"status": "refused", "reason": "unreadable"}
    return {
        "status": "document_read",
        "format": suffix,
        "snapshot": hashlib.sha256(raw).hexdigest(),
        "text": preview,
        "scan_pages": list(extracted.review_pages),
        "more_text": bool(preview != extracted.text or extracted.unread_document_parts or extracted.review_pages),
    }


def run(args: list[str], stream: BinaryIO, out: TextIO) -> int:
    """Run an attachment review command line and write its JSON result to the output stream, returning an exit code."""
    try:
        document = len(args) == _DOCUMENT_ARGUMENTS and args[0] == "document" and args[1] in BINARY_FORMATS
        if not document and args not in (["list"], ["message"]) and (len(args) != _PREVIEW_ARGUMENTS or args[0] != "preview"):
            raise AttachmentRefused("attachment_selection_invalid")
        budget = MAX_BYTES if document else MAX_REVIEW_MESSAGE_BYTES
        raw = stream.read(budget + 1)
        if not raw or len(raw) > budget:
            raise AttachmentRefused("attachment_message_oversized")
        if document:
            result = _document(raw, args[1])
        elif args == ["message"]:
            result = read_plain_exported_message(raw)
        elif args == ["list"]:
            result = _list(raw)
        else:
            result = _preview(raw, args[1], args[2])
    except AttachmentRefused as error:
        result = {"status": "refused", "reason": str(error)}
    except (OSError, ValueError, UnicodeError, RecursionError):
        result = {"status": "refused", "reason": "attachment_message_unavailable"}
    out.write(json.dumps(result, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], sys.stdin.buffer, sys.stdout))
