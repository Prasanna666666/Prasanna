"""Exact evidence: a citation points into one immutable version of a source and is checked deterministically; anything that does not check fails closed."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from typing import Any, Protocol

from .rules import load_rules

CONTEXT_SIDE = 800
PHOTO_SENT_NOW = "The photo sent with this question."  # how the passage of a picture sent with the question begins (CHAT-03)


class CitationError(Exception):
    """A citation failed. `reason` is a code; no content."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class StoredSource:
    """A stored source: its ID, type and text."""

    source_id: str
    source_type: str
    text: str
    page_starts: tuple[int, ...] = ()
    blocks: tuple[tuple[int, int], ...] = ()
    parts: dict[str, tuple[int, int]] = field(default_factory=dict)
    sensitivity: str | None = None  # the TRUSTED label of this source, set by the side that stored it (never by a retriever); None means the type's default
    dated: str | None = None  # when this version of the source was made (file modification time, message date), as an ISO 8601 time; None if unknown
    form: str | None = None  # a document's file format (pdf, docx, text, markdown), set by the index that stored it; None for a message or record
    title: str | None = None  # a document's file name (DOC-04), set by the index that stored it; None for a message or record

    @cached_property
    def version_sha256(self) -> str:
        """Return the SHA-256 digest of the source text."""
        return sha256_text(self.text)


class SourceStore(Protocol):
    """Store that returns a stored source by its ID."""

    def get(self, source_id: str) -> StoredSource | None:
        """Return the stored source with the given ID, or None when it is absent."""
        ...


def dated(timestamp: float | None) -> str | None:
    """A stored POSIX time as an ISO 8601 UTC time (seconds), or None when there is none or it is not a usable time."""
    if timestamp is None:
        return None
    try:
        return datetime.fromtimestamp(float(timestamp), UTC).replace(microsecond=0).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def sha256_text(text: str) -> str:
    """Return the SHA-256 hex digest of a text in UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bounds(locator: dict[str, Any], source: StoredSource) -> tuple[int, int]:
    kind = locator["kind"]
    try:
        if kind == "page":
            # Python indexing would accept -1 (the last page) or a string-typed number would raise TypeError; only a real page number is a locator.
            page = locator["page"]
            if type(page) is not int or not 1 <= page <= len(source.page_starts):
                raise CitationError("locator_mismatch")
            start = source.page_starts[page - 1]
            end = source.page_starts[page] if page < len(source.page_starts) else len(source.text)
            return start, end
        if kind == "block":
            block = locator["block"]
            if type(block) is not int or not 0 <= block < len(source.blocks):
                raise CitationError("locator_mismatch")
            return source.blocks[block]
        if kind == "message_part":
            return source.parts[locator["message_part"]]
    except (IndexError, KeyError):
        raise CitationError("locator_mismatch") from None
    if kind == "span_only":
        return 0, len(source.text)
    raise CitationError("locator_mismatch")


def resolve(ref: dict[str, Any], store: SourceStore) -> str:
    """The exact text a reference points at, or CitationError. Stale (different version), wrong type, outside the locator or outside the text: all fail."""
    source = store.get(ref["source_id"])
    if source is None:
        raise CitationError("unresolvable")
    return resolve_stored(ref, source)


def resolve_stored(ref: dict[str, Any], source: StoredSource) -> str:
    """Verify a span against the same immutable snapshot used for its display metadata."""
    if source.source_id != ref["source_id"]:
        raise CitationError("unresolvable")
    if source.version_sha256 != ref["version_sha256"]:
        raise CitationError("stale")
    if source.source_type != ref["source_type"]:
        raise CitationError("type_mismatch")
    start, end = ref["span"]["start"], ref["span"]["end"]
    low, high = _bounds(ref["locator"], source)
    if not (0 <= start < end <= len(source.text)) or not (low <= start and end <= high):
        raise CitationError("out_of_range")
    return source.text[start:end]


_WORDS = re.compile(r"\w+(?:[.,:/-]\w+)*")


def settle_quote(quote: str, text: str) -> str | None:
    """The exact words of `text` that a slightly miscopied quote points at: the same words with other spacing, case or punctuation, or the one line
    that holds every figure and most words of it. None when `text` says nothing like it. What is returned always stands in `text` verbatim."""
    if quote in text:
        return quote
    said = [word.casefold() for word in _WORDS.findall(quote)]
    if not said:
        return None
    found = list(_WORDS.finditer(text))
    words = [match.group().casefold() for match in found]
    for start in range(len(words) - len(said) + 1):
        if words[start : start + len(said)] == said:
            return text[found[start].start() : found[start + len(said) - 1].end()]
    figures = {word for word in said if any(char.isdecimal() for char in word)}
    best, share = None, 0.0
    for line in text.splitlines():
        held = {word.casefold() for word in _WORDS.findall(line)}
        overlap = len(held & set(said)) / len(set(said))
        if figures <= held and overlap > share:
            best, share = line.strip(), overlap
    return best if share >= _SAME_LINE else None


_SAME_LINE = 0.6  # the share of a quote's words one line must hold to be the line it was copied from


def check_citation(citation: dict[str, Any], store: SourceStore) -> str:
    """The cited span's text if the citation holds; a quote must appear verbatim inside it."""
    evidence = citation.get("evidence") if isinstance(citation, dict) else None
    if not isinstance(evidence, dict):
        raise CitationError("malformed")
    text = resolve(evidence, store)
    if "quote" in citation and citation["quote"] not in text:
        raise CitationError("quote_mismatch")
    return text


def preview_context(ref: dict[str, Any], source: StoredSource) -> dict[str, Any]:
    """Bounded context within the precise citation locator, never a different message part or record."""
    resolve_stored(ref, source)
    start, end = ref["span"]["start"], ref["span"]["end"]
    low, high = _bounds(ref["locator"], source)
    if source.source_type == load_rules().mail_index_source and ref["locator"]["kind"] != "message_part":
        containing = [(a, b) for a, b in source.parts.values() if a <= start and end <= b]
        low, high = containing[0] if len(containing) == 1 else (start, end)
    before, after = max(low, start - CONTEXT_SIDE), min(high, end + CONTEXT_SIDE)
    return {
        "before": source.text[before:start],
        "after": source.text[end:after],
        "earlier_omitted": before > low,
        "later_omitted": after < high,
    }
