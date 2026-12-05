"""Byte-only parsing and passage offsets for the supported local document formats."""

from __future__ import annotations

import io
import logging
import re
import time
import warnings
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

MAX_BYTES = 2_000_000  # a larger file is 'oversized': it is reported, never truncated
MAX_BLOCK_CHARS = 1_200  # a longer paragraph is split into several blocks, each its own exact locator
MAX_BLOCKS = 5_000  # a document that would need more blocks is 'oversized' (a parser bomb is refused, not cut)
MAX_TEXT_CHARS = 4 * MAX_BYTES  # more extracted text than this from a (compressed) file is 'oversized': a decompression bomb is refused, not cut
MAX_PAGES = 2_000  # a PDF with more pages is 'oversized'
MAX_ZIP_MEMBERS = 2_000  # an Office file listing more parts is 'corrupt' (a zip bomb or not an Office file)
EXTRACT_SECONDS = 20.0  # the parsing process is stopped if a binary document is still not extracted after this long
_BREAK = re.compile(r"\n[ \t\r]*\n")  # a blank line ends a paragraph
_CREATED = re.compile(r"\A---\r?\n(?:.*\r?\n)*?created:[ \t]*(\d{4}-\d{2}-\d{2})[ \t]*\r?\n(?:.*\r?\n)*?---[ \t]*(?:\r?\n|\Z)")


class ExtractionError(Exception):
    """A document that cannot be extracted in full. `reason` is a code (never content): unsupported_format, encrypted, corrupt, oversized, unreadable or timeout."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Extracted:
    text: str
    blocks: tuple[tuple[int, int], ...]
    created: str | None = None  # a date the document itself states: kept separately, never used for ordering
    pages: tuple[int, ...] = ()  # PDF: the offset in `text` where each page starts (page 1 at 0); a passage is then cited by its page


class Extractor(Protocol):
    def extract(self, data: bytes) -> Extracted: ...


def paragraph_blocks(text: str) -> tuple[tuple[int, int], ...]:
    out: list[tuple[int, int]] = []
    edges = [0, *(i for m in _BREAK.finditer(text) for i in (m.start(), m.end())), len(text)]
    for low, high in zip(edges[::2], edges[1::2], strict=True):
        piece = text[low:high]
        start, end = low + len(piece) - len(piece.lstrip()), low + len(piece.rstrip())
        if end <= start:
            continue
        while end - start > MAX_BLOCK_CHARS:
            cut = text.rfind(" ", start + MAX_BLOCK_CHARS // 2, start + MAX_BLOCK_CHARS)
            cut = start + MAX_BLOCK_CHARS if cut < 0 else cut
            out.append((start, cut))
            start = cut + (1 if text[cut : cut + 1].isspace() else 0)
        out.append((start, end))
        if len(out) > MAX_BLOCKS:
            raise ExtractionError("oversized")
    return tuple(b for b in out if b[1] > b[0])


def _created(text: str) -> str | None:
    found = _CREATED.match(text)
    try:
        return date.fromisoformat(found.group(1)).isoformat() if found else None
    except ValueError:
        return None  # an impossible date is no date; it is not guessed


class TextExtractor:
    """Plain UTF-8 text and Markdown. Strict: invalid UTF-8 or a NUL byte is 'corrupt' (a binary file in disguise), never decoded with replacement characters."""

    def extract(self, data: bytes) -> Extracted:
        if len(data) > MAX_BYTES:
            raise ExtractionError("oversized")
        if b"\x00" in data:
            raise ExtractionError("corrupt")
        try:
            text = data.decode("utf-8-sig")  # a leading byte-order mark is dropped; evidence offsets are into this exact text, whose hash is the version
        except UnicodeDecodeError:
            raise ExtractionError("corrupt") from None
        blocks = paragraph_blocks(text)
        if not blocks:
            raise ExtractionError("corrupt")  # nothing extractable: a file that yields no text is not 'indexed'
        return Extracted(text, blocks, _created(text))


_CFB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # an OLE compound file: how Office stores a password-protected .docx
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocxExtractor:
    """Word .docx (zip + hardened XML). One paragraph of the document is one block, so a citation names the paragraph. Refused, never guessed or cut:
    a password-protected file or an encrypted zip part ('encrypted'), a file that is not a valid Office zip, has no document part, declares a DTD or entity (an entity
    bomb or external entity) or has invalid XML ('corrupt'), and a part that expands beyond the text limit ('oversized')."""

    def extract(self, data: bytes) -> Extracted:
        if len(data) > MAX_BYTES:
            raise ExtractionError("oversized")
        if data.startswith(_CFB):
            raise ExtractionError("encrypted")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if len(members) > MAX_ZIP_MEMBERS:
                    raise ExtractionError("corrupt")
                if any(m.flag_bits & 0x1 for m in members):
                    raise ExtractionError("encrypted")
                info = next((m for m in members if m.filename == "word/document.xml"), None)
                if info is None:
                    raise ExtractionError("corrupt")
                if info.file_size > MAX_TEXT_CHARS:
                    raise ExtractionError("oversized")
                with archive.open(info) as part:
                    xml = part.read(MAX_TEXT_CHARS + 1)  # the declared size is not trusted: at most one byte past the limit is ever inflated
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError, NotImplementedError, RuntimeError):
            raise ExtractionError("corrupt") from None
        if len(xml) > MAX_TEXT_CHARS:
            raise ExtractionError("oversized")
        text = "\n\n".join(self._paragraphs(xml))
        blocks = paragraph_blocks(text)
        if not blocks:
            raise ExtractionError("unreadable")  # a document without any text is not 'indexed'
        return Extracted(text, blocks)

    @staticmethod
    def _paragraphs(xml: bytes) -> list[str]:
        out: list[str] = []
        stack: list[list[str]] = []
        try:
            for event, element in ElementTree.iterparse(io.BytesIO(xml), events=("start", "end"), forbid_dtd=True):
                tag = element.tag
                if event == "start":
                    if tag == f"{_W}p":
                        stack.append([])
                    continue
                if tag == f"{_W}p" and stack:
                    piece = "".join(stack.pop()).strip()
                    if piece:
                        out.append(piece)
                elif stack and tag == f"{_W}t":
                    stack[-1].append(element.text or "")
                elif stack and tag == f"{_W}tab":
                    stack[-1].append("\t")
                elif stack and tag in (f"{_W}br", f"{_W}cr"):
                    stack[-1].append("\n")
                if tag != f"{_W}t":
                    element.clear()
        except (ParseError, DefusedXmlException):
            raise ExtractionError("corrupt") from None
        return [re.sub(r"\n[ \t\r]*\n", "\n", p) for p in out]  # a paragraph stays one paragraph: its line breaks never make it two


class PdfExtractor:
    """PDF text, one page at a time, with the page each passage is on (`pages`), so a citation names the page. Uses pypdf (the optional `pdf` extra); without it a PDF
    is reported as unsupported. Refused, never guessed or cut: a password-protected PDF ('encrypted'), one pypdf cannot parse ('corrupt'), more than `MAX_PAGES` pages or
    `MAX_TEXT_CHARS` of text ('oversized'), no text layer at all ('unreadable': a scan is not read without OCR), and one still not done after `EXTRACT_SECONDS` ('timeout').
    pypdf's own log and warnings are silenced while it runs: they could carry fragments of the document."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock

    def extract(self, data: bytes) -> Extracted:
        if len(data) > MAX_BYTES:
            raise ExtractionError("oversized")
        if not data.lstrip()[:5] == b"%PDF-":
            raise ExtractionError("corrupt")
        deadline = self._clock() + EXTRACT_SECONDS
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                texts = self._page_texts(data, deadline)
        except ExtractionError:
            raise
        except Exception:  # noqa: BLE001 - any parser failure on untrusted bytes (a RecursionError included) is a 'corrupt' file, never a crash of the index
            raise ExtractionError("corrupt") from None
        if self._clock() > deadline:
            raise ExtractionError("timeout")
        starts, parts, at = [], [], 0
        for piece in texts:
            starts.append(at)
            parts.append(piece)
            at += len(piece) + 2
        text = "\n\n".join(parts)  # a blank line between pages: no block ever spans two pages
        blocks = paragraph_blocks(text)
        if not blocks:
            raise ExtractionError("unreadable")
        return Extracted(text, blocks, pages=tuple(starts))

    def _page_texts(self, data: bytes, deadline: float) -> list[str]:
        import pypdf

        reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ExtractionError("encrypted")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractionError("oversized")
        texts: list[str] = []
        total = 0
        for page in reader.pages:
            if self._clock() > deadline:
                raise ExtractionError("timeout")
            piece = (page.extract_text() or "").replace("\x00", "")
            total += len(piece)
            if total > MAX_TEXT_CHARS:
                raise ExtractionError("oversized")
            texts.append(piece.strip())
        return texts


logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)  # pypdf's messages can quote the document; they are never logged


def _pdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


# the audited formats; anything else is reported as unsupported
EXTRACTORS: dict[str, Extractor] = {".txt": TextExtractor(), ".md": TextExtractor(), ".docx": DocxExtractor()}
if _pdf_available():
    EXTRACTORS[".pdf"] = PdfExtractor()
