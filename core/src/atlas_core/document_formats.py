"""Byte-only parsing and passage offsets for the supported local document formats."""

from __future__ import annotations

import csv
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
from xml.etree.ElementTree import Element, ParseError  # nosec B405 - XML types only; parsing uses defusedxml

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

MAX_BYTES = 2_000_000  # a larger text or data file is 'oversized': it is reported, never truncated
MAX_DOCUMENT_BYTES = 25_000_000  # the same, for PDF and Office files, which carry pictures and fonts; what is taken out of them keeps the bounds below
LARGE_SUFFIXES = frozenset({".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"})
_MEDIA = re.compile(r"(?:^|/)media/[^/]+\.(?:png|jpe?g|gif|tiff?|bmp|emf|wmf|mp4|m4a|mp3|wav|mov|webp|heic)\Z", re.IGNORECASE)
MAX_BLOCK_CHARS = 1_200  # a longer paragraph is split into several blocks, each its own exact locator
MAX_BLOCKS = 5_000  # a document that would need more blocks is 'oversized' (a parser bomb is refused, not cut)
MAX_TEXT_CHARS = 4 * MAX_BYTES  # more extracted text than this from a (compressed) file is 'oversized': a decompression bomb is refused, not cut
MAX_PAGES = 2_000  # a PDF with more pages is 'oversized'
CELL_ADDRESS = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}\Z")
_PAGE_MARKS = frozenset({b"Do", b"INLINE IMAGE", b"sh", b"Tj", b"TJ", b"'", b'"', b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
_PDF_VECTOR_MARKS = frozenset({b"sh", b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
MAX_ZIP_MEMBERS = 2_000  # an Office file listing more parts is 'corrupt' (a zip bomb or not an Office file)
EXTRACT_SECONDS = 20.0  # the parsing process is stopped if a binary document is still not extracted after this long
_BREAK = re.compile(r"\n[ \t\r]*\n")  # a blank line ends a paragraph
_CREATED = re.compile(r"\A---\r?\n(?:.*\r?\n)*?created:[ \t]*(\d{4}-\d{2}-\d{2})[ \t]*\r?\n(?:.*\r?\n)*?---[ \t]*(?:\r?\n|\Z)")


def max_bytes(suffix: str) -> int:
    """The most bytes read from a file with this lower-case suffix."""
    return MAX_DOCUMENT_BYTES if suffix in LARGE_SUFFIXES else MAX_BYTES


class ExtractionError(Exception):
    """A document that cannot be extracted in full. `reason` is a code (never content): unsupported_format, encrypted, corrupt, oversized, unreadable or timeout."""

    def __init__(self, reason: str, review_pages: tuple[int, ...] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.review_pages = review_pages


@dataclass(frozen=True)
class Extracted:
    """Text extracted from a document, with the paragraph blocks it was split into."""

    text: str
    blocks: tuple[tuple[int, int], ...]
    created: str | None = None  # a date the document itself states: kept separately, never used for ordering
    review_pages: tuple[int, ...] = ()  # PDF: pages with visible marks but no usable text
    pages: tuple[int, ...] = ()  # PDF: the offset in `text` where each page starts (page 1 at 0); a passage is then cited by its page
    review_text_pages: tuple[int, ...] = ()  # PDF: affected pages that also have exact readable text
    unread_document_parts: bool = False  # DOCX: supported body is searchable but the package contains unparsed content
    # Where each located unit starts in `text`, as (offset, kind, number, cell): a DOCX or ODT "paragraph", a presentation "slide", or a workbook "sheet" and its cell.
    places: tuple[tuple[int, str, int, str], ...] = ()


class Extractor(Protocol):
    """Extractor that turns document bytes into text and paragraph blocks."""

    def extract(self, data: bytes) -> Extracted:
        """Extract the text and paragraph blocks from document bytes."""
        ...


def paragraph_blocks(text: str) -> tuple[tuple[int, int], ...]:
    """Split extracted text into paragraph blocks by its break markers."""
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


def _places(passages: list[str], kind: str, numbers: list[int]) -> tuple[tuple[int, str, int, str], ...]:
    """The offset of each passage in the blank-line-joined text, with the paragraph or slide it came from."""
    out: list[tuple[int, str, int, str]] = []
    at = 0
    for passage, number in zip(passages, numbers, strict=True):
        out.append((at, kind, number, ""))
        at += len(passage) + 2
    return tuple(out)


def _cell_places(text: str, cells: list[tuple[str, int, str]]) -> tuple[tuple[int, str, int, str], ...]:
    """Each quoted cell's offset, found in the order the cells were written; only separators lie between two of them."""
    out: list[tuple[int, str, int, str]] = []
    at = 0
    for quoted, sheet, address in cells:
        start = text.index(quoted, at)
        out.append((start, "sheet", sheet, address))
        at = start + len(quoted)
    return tuple(out)


def _column_letters(column: int) -> str:
    letters = []
    while column > 0:
        column, digit = divmod(column - 1, 26)
        letters.append(chr(ord("A") + digit))
    return "".join(reversed(letters))


def delimited_location(text: str, delimiter: str, position: int) -> tuple[int, str]:
    """The record number (blank records count) and the cell, such as "B2", that hold the character at `position` of delimited text."""
    stream = io.StringIO(text, newline="")
    start = 0
    for row, _ in enumerate(csv.reader(stream, delimiter=delimiter), 1):
        following = stream.tell()
        if position < following:
            before = next(csv.reader(io.StringIO(text[start:position], newline=""), delimiter=delimiter), [])
            return row, f"{_column_letters(max(1, len(before)))}{row}"
        start = following
    raise ValueError("position outside the text")


def _created(text: str) -> str | None:
    found = _CREATED.match(text)
    try:
        return date.fromisoformat(found.group(1)).isoformat() if found else None
    except ValueError:
        return None  # an impossible date is no date; it is not guessed


def _strict_text(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise ExtractionError("oversized")
    if b"\x00" in data:
        raise ExtractionError("corrupt")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ExtractionError("corrupt") from None


class TextExtractor:
    """Plain UTF-8 text and Markdown, with exact substrings for citations."""

    def extract(self, data: bytes) -> Extracted:
        """Extract plain text from document bytes that must be valid UTF-8."""
        text = _strict_text(data)
        blocks = paragraph_blocks(text)
        if not blocks:
            raise ExtractionError("corrupt")
        return Extracted(text, blocks, _created(text))


class DelimitedTextExtractor:
    """UTF-8 delimited text only. Never alter cell spelling, type values, or evaluate formulas."""

    def __init__(self, delimiter: str) -> None:
        self.delimiter = delimiter

    def extract(self, data: bytes) -> Extracted:
        """Extract text from delimited data bytes, reading each row as a line."""
        text = _strict_text(data)
        stream = io.StringIO(text, newline="")
        blocks: list[tuple[int, int]] = []
        start = 0
        try:
            for row in csv.reader(stream, delimiter=self.delimiter, strict=True):
                following = stream.tell()
                # Quote spans address the original record, including embedded newlines.
                end = following
                if text[end - 2 : end] == "\r\n":
                    end -= 2
                elif text[end - 1 : end] in "\r\n":
                    end -= 1
                if any(cell.strip() for cell in row):
                    if end - start > MAX_BLOCK_CHARS or len(blocks) >= MAX_BLOCKS:
                        raise ExtractionError("oversized")
                    blocks.append((start, end))
                start = following
        except csv.Error:
            raise ExtractionError("corrupt") from None
        if not blocks:
            raise ExtractionError("corrupt")
        return Extracted(text, tuple(blocks))


class RecordTextExtractor:
    """Bank downloads as text, one block per transaction: QIF records end with a line '^'; OFX transactions are the <STMTTRN> entries.
    The text is kept exactly as the bank wrote it, so every citation is a real span of it."""

    def __init__(self, kind: str) -> None:
        self.kind = kind

    def extract(self, data: bytes) -> Extracted:
        """Extract text from a financial export file in the given kind (such as QIF or OFX)."""
        text = _strict_text(data)
        if self.kind == "qif":
            spans = _qif_spans(text)
        elif self.kind == "ics":
            spans = _ics_spans(text)
        else:
            spans = _ofx_spans(text)
        if not spans:
            raise ExtractionError("corrupt")
        if len(spans) > MAX_BLOCKS or any(end - start > MAX_BLOCK_CHARS for start, end in spans):
            raise ExtractionError("oversized")
        return Extracted(text, tuple(spans))


def _qif_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = at = 0
    for line in text.splitlines(keepends=True):
        if line.strip() == "^":
            if text[start:at].strip():
                spans.append((start, at))
            start = at + len(line)
        at += len(line)
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def _ics_spans(text: str) -> list[tuple[int, int]]:
    """One block per calendar component (a task or an event): an exported Reminders list is an .ics calendar of tasks."""
    spans: list[tuple[int, int]] = []
    for kind in ("VTODO", "VEVENT"):
        for match in re.finditer(rf"BEGIN:{kind}\r?\n.*?END:{kind}", text, flags=re.S):
            spans.append((match.start(), match.end()))
    spans.sort()
    return spans


def _ofx_spans(text: str) -> list[tuple[int, int]]:
    marks = [m.start() for m in re.finditer(r"<STMTTRN>", text)]
    spans: list[tuple[int, int]] = []
    for index, begin in enumerate(marks):
        end = marks[index + 1] if index + 1 < len(marks) else len(text)
        closing = text.find("</STMTTRN>", begin, end)
        spans.append((begin, closing + len("</STMTTRN>") if closing >= 0 else end))
    return spans


def _health_xml_from_zip(data: bytes) -> bytes:
    """The export.xml inside an Apple Health export.zip. A zip with no such member, or with more than one, is unsupported."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if len(archive.infolist()) > MAX_ZIP_MEMBERS:
                raise ExtractionError("corrupt")
            names = [name for name in ("export.xml", "apple_health_export/export.xml") if any(m.filename == name for m in archive.infolist())]
            if len(names) != 1:
                raise ExtractionError("unsupported_format")
            return _bounded_zip_part(archive, names[0], MAX_BYTES)
    except zipfile.BadZipFile:
        raise ExtractionError("corrupt") from None


_HEALTH_PREFIX = re.compile(r"^HK(?:Quantity|Category|Workout|Activity)?(?:TypeIdentifier|ActivityType)?")


def _words(identifier: str | None) -> str | None:
    """'HKQuantityTypeIdentifierBodyMass' -> 'Body Mass', so a search for the words finds the record."""
    if not identifier:
        return None
    name = _HEALTH_PREFIX.sub("", identifier)
    return " ".join(re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)) or identifier


def _health_line(element: Element) -> str:
    """One Record or Workout element as '<date> <type> <value> <unit>', leaving out any empty field."""
    fields: tuple[str | None, ...]
    if element.tag == "Record":
        fields = (element.get("startDate"), _words(element.get("type")), element.get("value"), element.get("unit"))
    else:
        fields = (element.get("startDate"), "Workout", _words(element.get("workoutActivityType")), element.get("duration"), element.get("durationUnit"))
    return " ".join(v for v in fields if v)


class HealthExportExtractor:
    """An Apple Health export, as export.xml or as the export.zip that contains it. One block per Record or Workout, written as
    '<date> <type> <value> <unit>'. The XML is parsed with DTDs forbidden, so entity expansion cannot be used. Any other XML or zip is
    unsupported."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from an Office Open XML document, rejecting unsafe or oversized input."""
        if data[:4] == b"PK\x03\x04":
            data = _health_xml_from_zip(data)
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ExtractionError("corrupt")
        try:
            root = ElementTree.fromstring(data, forbid_dtd=True)
        except (ParseError, DefusedXmlException):
            raise ExtractionError("corrupt") from None
        if root.tag != "HealthData":
            raise ExtractionError("unsupported_format")
        lines = [_health_line(element) for element in root.iter() if element.tag in {"Record", "Workout"}]
        if not lines:
            raise ExtractionError("corrupt")
        text = "\n".join(lines)
        blocks = []
        at = 0
        for line in lines:
            blocks.append((at, at + len(line)))
            at += len(line) + 1
        if len(blocks) > MAX_BLOCKS or any(end - start > MAX_BLOCK_CHARS for start, end in blocks):
            raise ExtractionError("oversized")
        return Extracted(text, tuple(blocks))


_CFB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # an OLE compound file: how Office stores a password-protected .docx
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC_ALT = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"
_DOCX_EXTRA = re.compile(r"word/(?:header[^/]*|footer[^/]*|footnotes|endnotes|comments[^/]*)\.xml|word/(?:charts|diagrams|embeddings|media)/.+", re.IGNORECASE)
_WORD_SKIP = frozenset({_MC_ALT, f"{_W}drawing", f"{_W}pict", f"{_W}object", f"{_W}altChunk"})
_WORD_PRIOR = frozenset({f"{_W}del", f"{_W}moveFrom"})
_WORD_HIDDEN = frozenset({f"{_W}vanish", f"{_W}webHidden"})
_ODF_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_ODF_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_ODF_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_ODF_DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
_ODF_STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"
_ODF_PRESENTATION = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"
_ODF_MANIFEST = "{urn:oasis:names:tc:opendocument:xmlns:manifest:1.0}"
_ODT_MIME = b"application/vnd.oasis.opendocument.text"
_ODP_MIME = b"application/vnd.oasis.opendocument.presentation"
_ODS_MIME = b"application/vnd.oasis.opendocument.spreadsheet"
_ODF_MEDIA_TYPE_LIMIT = 256
_ODF_CONTAINERS = frozenset({f"{_ODF_TEXT}{tag}" for tag in ("section", "list", "list-header", "list-item")}) | frozenset(
    f"{_ODF_TABLE}{tag}" for tag in ("table", "table-header-rows", "table-rows", "table-row", "table-cell")
)


def _bounded_zip_part(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    members = [member for member in archive.infolist() if member.filename == name]
    if len(members) != 1:
        raise ExtractionError("corrupt")
    if members[0].file_size > limit:
        raise ExtractionError("oversized")
    with archive.open(members[0]) as stream:
        extracted = stream.read(limit + 1)
    if len(extracted) > limit:
        raise ExtractionError("oversized")
    return extracted


def _odp_layout_shown(styles: tuple[Element, ...]) -> bool:
    layout = [node for tree in styles for node in tree.iter(f"{_ODF_DRAW}layer") if node.get(f"{_ODF_DRAW}name") == "layout"]
    return all(_odp_shown(layer) for layer in layout)


def _odf_has_extras(root: Element, members: list[zipfile.ZipInfo]) -> bool:
    """Whether the document carries scripts, pictures, embedded objects or a styles part, none of which this reader extracts."""
    scripts = root.findall(f"{_ODF_OFFICE}scripts")
    return any(len(node) > 0 or node.attrib or (node.text or "").strip() for node in scripts) or any(
        member.filename.startswith(("Pictures/", "Object", "Scripts/", "Basic/", "Dialogs/")) or member.filename == "styles.xml" for member in members
    )


def _odf_style_roots(archive: zipfile.ZipFile, kind: str, root: Element) -> tuple[Element, ...]:
    styles: tuple[Element, ...] = (root,)
    if kind in {"presentation", "spreadsheet"} and "styles.xml" in archive.namelist():
        styles += (_zip_xml_part(archive, "styles.xml", f"{_ODF_OFFICE}document-styles"),)
    return styles


def _odf_body(data: bytes, mime: bytes, kind: str) -> tuple[Element, bool, tuple[Element, ...]]:
    """Open just the format declaration, manifest and body; never extract the ZIP to disk."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ZIP_MEMBERS:
                raise ExtractionError("oversized")
            if any(member.flag_bits & 1 for member in members):
                raise ExtractionError("encrypted")
            if _bounded_zip_part(archive, "mimetype", _ODF_MEDIA_TYPE_LIMIT) != mime:
                raise ExtractionError("corrupt")
            manifest = ElementTree.fromstring(_bounded_zip_part(archive, "META-INF/manifest.xml", MAX_BYTES), forbid_dtd=True)
            if manifest.tag != f"{_ODF_MANIFEST}manifest":
                raise ExtractionError("corrupt")
            if next(manifest.iter(f"{_ODF_MANIFEST}encryption-data"), None) is not None:
                raise ExtractionError("encrypted")
            root = ElementTree.fromstring(_bounded_zip_part(archive, "content.xml", MAX_TEXT_CHARS), forbid_dtd=True)
            if root.tag != f"{_ODF_OFFICE}document-content":
                raise ExtractionError("corrupt")
            bodies = root.findall(f"{_ODF_OFFICE}body/{_ODF_OFFICE}{kind}")
            if len(bodies) != 1:
                raise ExtractionError("corrupt")
            # Styles, including headers and footers, and embedded parts are outside this reader.
            return bodies[0], _odf_has_extras(root, members), _odf_style_roots(archive, kind, root)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError, NotImplementedError, RuntimeError, ParseError, DefusedXmlException):
        raise ExtractionError("corrupt") from None


# Parts that are not the running text of the document: their paragraphs are not numbered (as for text boxes and deletions in a .docx).
_ODT_ASIDE = frozenset({f"{_ODF_TEXT}tracked-changes", f"{_ODF_TEXT}note", f"{_ODF_OFFICE}annotation"})
# Elements whose paragraphs are part of the running text, in the order written.
_ODT_FLOW = (
    _ODF_CONTAINERS
    | {f"{_ODF_TABLE}table-row-group", f"{_ODF_TEXT}numbered-paragraph", f"{_ODF_TEXT}index-body", f"{_ODF_TEXT}index-title"}
    | frozenset(
        f"{_ODF_TEXT}{tag}"
        for tag in ("table-of-content", "illustration-index", "table-index", "object-index", "user-index", "alphabetical-index", "bibliography")
    )
)
_ODT_PARAGRAPHS = frozenset({f"{_ODF_TEXT}p", f"{_ODF_TEXT}h"})


def _odt_numbers(body: Element) -> dict[Element, int]:
    """Each paragraph or heading of the running text with its place among them, empty, hidden and unread ones included. Empty when they
    cannot all be counted: a repeated row or cell that holds paragraphs, or paragraphs inside an element this reader does not know."""
    numbers: dict[Element, int] = {}
    stack = [iter(body)]
    while stack:
        node = next(stack[-1], None)
        if node is None:
            stack.pop()
            continue
        if node.tag in _ODT_PARAGRAPHS:
            numbers[node] = len(numbers) + 1
        elif node.tag not in _ODT_ASIDE and not node.tag.startswith(_ODF_DRAW):
            repeated = node.get(f"{_ODF_TABLE}number-rows-repeated", "1") != "1" or node.get(f"{_ODF_TABLE}number-columns-repeated", "1") != "1"
            if node.tag in _ODT_FLOW and not repeated:
                stack.append(iter(node))
            elif any(inner.tag in _ODT_PARAGRAPHS for inner in node.iter()):
                return {}
    return numbers


def _odt_hidden(element) -> bool:
    return (
        element.attrib.get(f"{_ODF_TEXT}display", "true") != "true" or f"{_ODF_TEXT}condition" in element.attrib or f"{_ODF_TABLE}visibility" in element.attrib
    )


def _odt_inline(element) -> tuple[str, bool]:
    if _odt_hidden(element) or element.tag == f"{_ODF_TEXT}hidden-paragraph":
        return "", True
    fragments = [element.text or ""]
    partial = False
    total = len(fragments[0])
    for child in element:
        value, omitted = _odt_inline_text(child)
        tail = child.tail or ""
        total += len(value) + len(tail)
        if total > MAX_TEXT_CHARS:
            raise ExtractionError("oversized")
        fragments.extend((value, tail))
        partial |= omitted
    return "".join(fragments), partial


def _odt_inline_text(element) -> tuple[str, bool]:
    if _odt_hidden(element):
        return "", True
    tag = element.tag
    if tag in (f"{_ODF_TEXT}span", f"{_ODF_TEXT}a"):
        return _odt_inline(element)
    if tag == f"{_ODF_TEXT}s":
        count = element.attrib.get(f"{_ODF_TEXT}c", "1")
        if not count.isascii() or not count.isdigit() or len(count) > len(str(MAX_BLOCK_CHARS)) or not 1 <= int(count) <= MAX_BLOCK_CHARS:
            raise ExtractionError("oversized")
        return " " * int(count), False
    if tag == f"{_ODF_TEXT}tab":
        return "\t", False
    if tag == f"{_ODF_TEXT}line-break":
        return "\n", False
    return "", True  # annotations, fields, embedded content and unknown inline data are not quoted


class OdtExtractor:
    """Index literal paragraphs from OpenDocument Text, without rendering, external references or scripts."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from an OpenDocument text file, refusing oversized input."""
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ExtractionError("oversized")
        body, partial, _ = _odf_body(data, _ODT_MIME, "text")
        paragraphs: list[str] = []
        numbering, numbers = _odt_numbers(body), []
        stack, total = [iter(body)], 0
        while stack:
            node = next(stack[-1], None)
            if node is None:
                stack.pop()
            elif not _odt_hidden(node) and node.tag in _ODF_CONTAINERS:
                stack.append(iter(node))
            elif not _odt_hidden(node) and node.tag in (f"{_ODF_TEXT}p", f"{_ODF_TEXT}h"):
                if next(node.iter(f"{_ODF_TEXT}hidden-paragraph"), None) is not None:
                    partial = True
                    continue
                try:
                    literal, omitted = _odt_inline(node)
                except RecursionError:
                    raise ExtractionError("oversized") from None
                partial |= omitted
                if omitted:
                    continue  # never join two text fragments across content we could not read
                if literal := literal.strip():
                    total += len(literal) + 2
                    if total > MAX_TEXT_CHARS or len(paragraphs) >= MAX_BLOCKS:
                        raise ExtractionError("oversized")
                    paragraphs.append(literal)
                    numbers.append(numbering.get(node, 0))
            else:
                partial = True
        text = "\n\n".join(paragraphs)
        blocks = paragraph_blocks(text)
        if not blocks:
            raise ExtractionError("unread_document_parts" if partial else "unreadable")
        places = _places(paragraphs, "paragraph", numbers) if all(numbers) else ()  # all or none: a gap would borrow a neighbour's number
        return Extracted(text, blocks, unread_document_parts=partial, places=places)


def _odp_shown(element: Element) -> bool:
    return all(
        element.get(field) in (None, "visible", "true")
        for field in (
            f"{_ODF_PRESENTATION}visibility",
            f"{_ODF_DRAW}display",
            f"{_ODF_TEXT}display",
        )
    )


_ODP_LIST = frozenset(f"{_ODF_TEXT}{tag}" for tag in ("list", "list-item", "list-header"))


def _odp_text_rows(box: Element, paragraphs: list[Element]) -> bool:
    """Preserve each visible literal bullet as its own paragraph, without inventing bullet labels."""
    stack = [iter(box)]
    skipped = False
    while stack:
        item = next(stack[-1], None)
        if item is None:
            stack.pop()
        elif _odt_hidden(item) or not _odp_shown(item):
            skipped = True
        elif item.tag in _ODP_LIST:
            stack.append(iter(item))
        elif item.tag in (f"{_ODF_TEXT}p", f"{_ODF_TEXT}h"):
            if len(paragraphs) == MAX_BLOCKS:
                raise ExtractionError("oversized")
            paragraphs.append(item)
        else:
            skipped = True
    return skipped


def _odp_boxes(slide: Element) -> tuple[list[Element], bool]:
    """Only direct text frames. Do not traverse notes, OLE objects, charts, hidden shapes, groups or opaque layers."""
    paragraphs: list[Element] = []
    skipped = False
    for frame in slide:
        if (
            frame.tag != f"{_ODF_DRAW}frame"
            or not _odp_shown(frame)
            or frame.get(f"{_ODF_DRAW}layer") not in (None, "layout")
            or frame.get(f"{_ODF_PRESENTATION}placeholder") not in (None, "false")
        ):
            skipped = True
            continue
        boxes = list(frame)
        if len(boxes) != 1 or boxes[0].tag != f"{_ODF_DRAW}text-box" or not _odp_shown(boxes[0]):
            skipped = True
            continue
        skipped |= _odp_text_rows(boxes[0], paragraphs)
    return paragraphs, skipped


class OdpExtractor:
    """Literal paragraphs in explicit slide text boxes, with original slide numbers."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from an OpenDocument presentation, refusing oversized input."""
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ExtractionError("oversized")
        body, partial, styles = _odf_body(data, _ODP_MIME, "presentation")
        if not _odp_layout_shown(styles):
            raise ExtractionError("unread_document_parts")
        slides = body.findall(f"{_ODF_DRAW}page")
        if len(slides) > MAX_PAGES:
            raise ExtractionError("oversized")
        partial |= len(slides) != len(body)
        passages: list[str] = []
        numbers: list[int] = []
        size = 0
        for number, slide in enumerate(slides, 1):
            if not _odp_shown(slide):
                partial = True
                continue
            lines, skipped = _odp_boxes(slide)
            partial |= skipped
            for line in lines:
                value, unread = _odp_paragraph(line)
                partial |= unread
                if value:
                    size = _append_slide_passages(value, number, passages, size)
            numbers += [number] * (len(passages) - len(numbers))
        if not passages:
            raise ExtractionError("unread_document_parts" if partial else "unreadable")
        text = "\n\n".join(passages)
        return Extracted(text, paragraph_blocks(text), unread_document_parts=partial, places=_places(passages, "slide", numbers))


def _odp_paragraph(line: Element) -> tuple[str, bool]:
    try:
        # Keep each published block tied to its slot; never join text across an omitted inline element.
        rendered, skipped = _odt_inline(line)
        rendered = rendered.replace("\n", " ").replace("\t", " ")
        if skipped or _SLIDE_UNSAFE_TEXT.search(rendered):
            return "", True
        return rendered.strip(), False
    except RecursionError:
        raise ExtractionError("oversized") from None


def _append_slide_passages(value: str, number: int, passages: list[str], size: int) -> int:
    prefix = f"Slide {number}: "
    room = MAX_BLOCK_CHARS - len(prefix)
    for low in range(0, len(value), room):
        piece = prefix + value[low : low + room]
        size += len(piece) + 2
        if len(passages) >= MAX_BLOCKS or size > MAX_TEXT_CHARS:
            raise ExtractionError("oversized")
        passages.append(piece)
    return size


_XL_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_XL_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_XL_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_XL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_XL_SHARED = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
_XL_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
_XL_TARGET = re.compile(r"(?:/xl/)?worksheets/[A-Za-z0-9._-]+\.xml\Z")
_XL_ADDRESS = re.compile(r"[A-Z]{1,3}([1-9][0-9]{0,6})\Z")
_XL_NUMBER = re.compile(r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][-+]?[0-9]+)?\Z")
_XL_MAX_DECLARED_XML = 3 * MAX_TEXT_CHARS
_XL_MAX_CELL_TEXT = MAX_BLOCK_CHARS // 2
_XL_MAX_SHEET_NAME = 31
_XL_INDEX_DIGITS = 8


def _declared_xml(members: list[zipfile.ZipInfo]) -> int:
    """The unpacked size the parts declare, without the pictures and recordings, which are never unpacked."""
    return sum(member.file_size for member in members if not _MEDIA.search(member.filename))


def _zip_xml_part(archive: zipfile.ZipFile, name: str, element: str):
    root = ElementTree.fromstring(_bounded_zip_part(archive, name, MAX_TEXT_CHARS), forbid_dtd=True)
    if root.tag != element:
        raise ExtractionError("corrupt")
    return root


def _xlsx_relations(archive: zipfile.ZipFile) -> tuple[dict[str, str], bool, bool]:
    root = _zip_xml_part(archive, "xl/_rels/workbook.xml.rels", f"{_XL_REL}Relationships")
    result: dict[str, str] = {}
    identities: set[str] = set()
    shared = False
    styles = False
    for relation in root.findall(f"{_XL_REL}Relationship"):
        identity = relation.get("Id")
        if not identity or identity in identities:
            raise ExtractionError("corrupt")
        identities.add(identity)
        path = relation.get("Target") or ""
        if relation.get("Type") == _XL_STYLES:
            if styles or path not in ("styles.xml", "/xl/styles.xml") or relation.get("TargetMode") not in (None, "Internal"):
                raise ExtractionError("unread_document_parts")
            styles = True
        if relation.get("TargetMode") not in (None, "Internal"):
            continue  # never resolve an external relationship
        if relation.get("Type") == _XL_TYPE and _XL_TARGET.fullmatch(path):
            result[identity] = "xl/" + path.removeprefix("/xl/")
        if relation.get("Type") == _XL_SHARED:
            if shared or path not in ("sharedStrings.xml", "/xl/sharedStrings.xml"):
                raise ExtractionError("unread_document_parts")
            shared = True
    return result, shared, styles


def _xlsx_rich(element) -> str:
    parts = []
    for child in element:
        if child.tag == f"{_XL_NS}t":
            parts.append(child.text or "")
        elif child.tag == f"{_XL_NS}r":
            parts.append(child.findtext(f"{_XL_NS}t", default=""))
    return "".join(parts)


def _xlsx_strings(archive: zipfile.ZipFile, linked: bool) -> list[str]:
    if not linked:
        return []
    root = _zip_xml_part(archive, "xl/sharedStrings.xml", f"{_XL_NS}sst")
    return [_xlsx_rich(child) for child in root.findall(f"{_XL_NS}si")]


def _xlsx_general_numbers(archive: zipfile.ZipFile, linked: bool) -> bool:
    if not linked:
        return "xl/styles.xml" not in archive.namelist()
    root = _zip_xml_part(archive, "xl/styles.xml", f"{_XL_NS}styleSheet")
    cell = root.find(f"{_XL_NS}cellXfs/{_XL_NS}xf")
    base = root.find(f"{_XL_NS}cellStyleXfs/{_XL_NS}xf")
    return cell is not None and cell.get("numFmtId") == "0" and cell.get("xfId", "0") == "0" and (base is None or base.get("numFmtId") == "0")


def _xlsx_cell(cell, shared: list[str], general_numbers: bool) -> tuple[str | None, bool]:
    value = cell.findtext(f"{_XL_NS}v")
    kind = cell.get("t", "n")
    if cell.find(f"{_XL_NS}f") is not None:
        return None, True  # stale cached formula outputs are not literal cells
    if kind == "inlineStr":
        inline = cell.find(f"{_XL_NS}is")
        return (_xlsx_rich(inline), False) if inline is not None else (None, True)
    if not value:
        return None, False
    if kind == "s":
        index = int(value) if value.isascii() and value.isdigit() and len(value) <= _XL_INDEX_DIGITS else len(shared)
        return (shared[index], False) if index < len(shared) else (None, True)
    if kind == "n" and general_numbers and cell.get("s", "0") == "0" and _XL_NUMBER.fullmatch(value):
        return value, False  # preserve literal decimal spelling; no number/date/currency conversion
    boolean = {"0": "FALSE", "1": "TRUE"}.get(value) if kind == "b" else None
    return boolean, boolean is None


def _xlsx_passages(cells: list[str]) -> list[str]:
    """Keep neighbouring values with their labels, without combining two worksheet rows."""
    out: list[str] = []
    current = ""
    for cell in cells:
        joined = current + " | " + cell if current else cell
        if len(joined) > MAX_BLOCK_CHARS:
            out.append(current)
            current = cell
        else:
            current = joined
    if current:
        out.append(current)
    return out


def _xlsx_cell_entry(row, cell, name: str, shared: list[str], seen: set[str], general_numbers: bool) -> tuple[bool, tuple[str, str, str] | None]:
    """One worksheet cell as (partial, entry); entry is (row number, quoted text, address) when the cell is citable."""
    address = cell.get("r") or ""
    value, omitted = _xlsx_cell(cell, shared, general_numbers and row.get("s", "0") == "0")
    if not omitted and (value is None or not value.strip()):
        return omitted, None
    if address in seen:
        raise ExtractionError("corrupt")  # no first-wins citations for contradictory records
    location = _XL_ADDRESS.fullmatch(address)
    if location is None or row.get("r", location[1]) != location[1]:
        return True, None
    if len(seen) >= MAX_BLOCKS:
        raise ExtractionError("oversized")
    seen.add(address)
    if value is None:
        return omitted, None
    if not value.isprintable():
        return True, None
    if len(value) > _XL_MAX_CELL_TEXT:
        raise ExtractionError("oversized")
    return omitted, (location[1], f"[{name}!{address}] {value}", address)


def _xlsx_row(row, name: str, shared: list[str], seen: set[str], general_numbers: bool) -> tuple[list[str], bool, list[tuple[str, str]]]:
    groups: dict[str, list[tuple[str, str]]] = {}
    partial = False
    for cell in row.findall(f"{_XL_NS}c"):
        omitted, entry = _xlsx_cell_entry(row, cell, name, shared, seen, general_numbers)
        partial |= omitted
        if entry is not None:
            groups.setdefault(entry[0], []).append((entry[1], entry[2]))
    chunks = [chunk for cells in groups.values() for chunk in _xlsx_passages([quoted for quoted, _ in cells])]
    return chunks, partial or len(groups) > 1, [cell for cells in groups.values() for cell in cells]


def _xlsx_sheet(root, name: str, shared: list[str], *, general_numbers: bool) -> tuple[list[str], bool, list[tuple[str, str]]]:
    data = root.find(f"{_XL_NS}sheetData")
    if data is None:
        return [], True, []
    formatting = root.find(f"{_XL_NS}sheetFormatPr")
    if formatting is not None and formatting.get("zeroHeight", "0") not in ("0", "false"):
        return [], True, []
    other_tags = {child.tag for child in root} - {f"{_XL_NS}{tag}" for tag in ("dimension", "sheetData", "sheetViews", "sheetFormatPr", "pageMargins", "cols")}
    partial = bool(other_tags)  # worksheet-level controls, drawings and overrides are not interpreted
    if any(col.get("hidden", "0") not in ("0", "false") or col.get("style", "0") != "0" for col in root.findall(f"{_XL_NS}cols/{_XL_NS}col")):
        # Column formatting can hide or reinterpret values. Refuse the worksheet
        # for this literal reader instead of ignoring column visibility.
        return [], True, []
    lines: list[str] = []
    cells: list[tuple[str, str]] = []
    seen: set[str] = set()
    for row in data.findall(f"{_XL_NS}row"):
        if row.get("hidden") not in (None, "0", "false"):
            partial = True
            continue
        found, omitted, quoted = _xlsx_row(row, name, shared, seen, general_numbers)
        lines.extend(found)
        cells.extend(quoted)
        partial |= omitted
    return lines, partial, cells


def _xlsx_cells(archive: zipfile.ZipFile) -> tuple[list[str], bool, list[tuple[str, int, str]]]:
    root = _zip_xml_part(archive, "xl/workbook.xml", f"{_XL_NS}workbook")
    sheets = root.find(f"{_XL_NS}sheets")
    if sheets is None:
        raise ExtractionError("corrupt")
    relations, linked_strings, linked_styles = _xlsx_relations(archive)
    shared = _xlsx_strings(archive, linked_strings)
    general_numbers = _xlsx_general_numbers(archive, linked_styles)
    seen: set[str] = set()
    names: set[str] = set()
    lines: list[str] = []
    cells: list[tuple[str, int, str]] = []
    partial = any(name.startswith(("xl/drawings/", "xl/externalLinks/", "xl/pivot", "xl/comments")) for name in archive.namelist())
    for number, sheet in enumerate(sheets.findall(f"{_XL_NS}sheet"), 1):
        name, path = sheet.get("name") or "", relations.get(sheet.get(_XL_RID) or "")
        if sheet.get("state", "visible") != "visible" or not path or path in seen or not name or not name.isprintable() or len(name) > _XL_MAX_SHEET_NAME:
            partial = True
            continue
        if name.casefold() in names:
            raise ExtractionError("corrupt")
        seen.add(path)
        names.add(name.casefold())
        parsed, omitted, quoted = _xlsx_sheet(_zip_xml_part(archive, path, f"{_XL_NS}worksheet"), name, shared, general_numbers=general_numbers)
        partial |= omitted
        if len(parsed) + len(lines) > MAX_BLOCKS:
            raise ExtractionError("oversized")
        lines.extend(parsed)
        cells.extend((text, number, address) for text, address in quoted)
    return lines, partial, cells


class XlsxExtractor:
    """Quoted literal workbook cells with sheet and cell labels; never evaluates formulas."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from a Word document, refusing oversized or unsafe input."""
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ExtractionError("oversized")
        if data.startswith(_CFB):
            raise ExtractionError("encrypted")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if len(members) > MAX_ZIP_MEMBERS or _declared_xml(members) > _XL_MAX_DECLARED_XML:
                    raise ExtractionError("oversized")
                if any(member.flag_bits & 1 for member in members):
                    raise ExtractionError("encrypted")
                lines, partial, cells = _xlsx_cells(archive)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError, NotImplementedError, RuntimeError, ParseError, DefusedXmlException):
            raise ExtractionError("corrupt") from None
        text = "\n\n".join(lines)
        if not text:
            raise ExtractionError("unread_document_parts" if partial else "unreadable")
        return Extracted(text, paragraph_blocks(text), unread_document_parts=partial, places=_cell_places(text, cells))


_ODS_MAX_ROWS = 1_048_576
_ODS_MAX_COLUMNS = 16_384


def _ods_repeat(node: Element, axis: str, limit: int) -> int:
    raw = node.get(f"{_ODF_TABLE}number-{axis}-repeated", "1")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > len(str(limit)) or not 1 <= int(raw) <= limit:
        raise ExtractionError("oversized")
    return int(raw)


def _ods_value(cell: Element) -> tuple[str | None, bool]:
    attributes = cell.attrib
    if any(f"{_ODF_TABLE}{key}" in attributes for key in ("formula", "number-columns-spanned", "number-rows-spanned")):
        return None, True
    kind = cell.get(f"{_ODF_OFFICE}value-type")
    if kind is None and len(cell) == 0:
        return None, False
    if len(cell) != 1 or cell[0].tag != f"{_ODF_TEXT}p":
        return None, True
    try:
        display, partial = _odt_inline(cell[0])
    except RecursionError:
        raise ExtractionError("oversized") from None
    if partial or not display.isprintable():
        return None, bool(display) or partial
    if len(display) > _XL_MAX_CELL_TEXT:
        raise ExtractionError("oversized")
    if _ods_literal(cell, kind, display):
        return display or None, False
    return None, True  # don't interpret dates, currencies, cached values or formatted numeric cells


def _ods_literal(cell: Element, kind: str | None, display: str) -> bool:
    """Whether a plain string or float cell shows exactly its stored literal value."""
    literal_string = kind == "string" and cell.get(f"{_ODF_OFFICE}string-value", display) == display
    literal_number = kind == "float" and cell.get(f"{_ODF_OFFICE}value") == display and _XL_NUMBER.fullmatch(display)
    return bool(literal_string or literal_number)


def _ods_row(row: Element, sheet: str, number: int, repeat: int, styles: _OdsStyles) -> tuple[list[str], bool, list[tuple[str, str]]]:
    if not _ods_shown(row, "table-row", styles):
        return [], True, []
    col, partial = 1, False
    cells: list[tuple[str, str]] = []
    for cell in row:
        if cell.tag not in (f"{_ODF_TABLE}table-cell", f"{_ODF_TABLE}covered-table-cell"):
            return [], True, []  # column coordinates are not trustworthy around an unknown node
        count = _ods_repeat(cell, "columns", _ODS_MAX_COLUMNS)
        if col + count - 1 > _ODS_MAX_COLUMNS:
            raise ExtractionError("oversized")
        value, omitted = _ods_value(cell) if cell.tag == f"{_ODF_TABLE}table-cell" else (None, True)
        partial |= omitted or (value is not None and (count != 1 or repeat != 1))
        if value is not None and count == repeat == 1:
            if len(cells) >= MAX_BLOCKS:
                raise ExtractionError("oversized")
            address = f"{_column_letters(col)}{number}"
            cells.append((f"[{sheet}!{address}] {value}", address))
        col += count
    return _xlsx_passages([quoted for quoted, _ in cells]), partial, cells


_OdsStyles = dict[tuple[str, str | None], bool]
_ODS_STYLE_FAMILIES = frozenset({"table", "table-row", "table-column"})
_ODS_ZERO_EXTENT = re.compile(r"[+-]?(?:0+(?:\.0*)?|\.0+)(?:cm|mm|in|pt|pc|px|\*)?\Z")


def _ods_styles(styles: tuple[Element, ...]) -> _OdsStyles:
    out: _OdsStyles = {}
    for tree in styles:
        for style in tree.iter():
            if style.tag not in (f"{_ODF_STYLE}style", f"{_ODF_STYLE}default-style"):
                continue
            family = style.get(f"{_ODF_STYLE}family") or ""
            if family not in _ODS_STYLE_FAMILIES:
                continue
            name = style.get(f"{_ODF_STYLE}name") if style.tag == f"{_ODF_STYLE}style" else None
            if style.tag == f"{_ODF_STYLE}style" and not name:
                continue
            key = family, name
            props = style.findall(f"{_ODF_STYLE}{family}-properties")
            dimensions = (f"{_ODF_STYLE}row-height", f"{_ODF_STYLE}column-width", f"{_ODF_STYLE}rel-column-width")
            out[key] = (
                key not in out
                and style.get(f"{_ODF_STYLE}parent-style-name") is None
                and all(
                    p.get(f"{_ODF_TABLE}display", "true") == "true" and all(not _ODS_ZERO_EXTENT.fullmatch(p.get(attr, "")) for attr in dimensions)
                    for p in props
                )
            )
    return out


def _ods_shown(node: Element, family: str, styles: _OdsStyles) -> bool:
    style = node.get(f"{_ODF_TABLE}style-name")
    return (
        node.get(f"{_ODF_TABLE}display", "true") == "true"
        and node.get(f"{_ODF_TABLE}visibility", "visible") == "visible"
        and styles.get((family, None), True)
        and (style is None or styles.get((family, style), False))
    )


def _ods_rows(sheet: Element, styles: _OdsStyles) -> tuple[list[Element], bool]:
    rows: list[Element] = []
    for child in sheet:
        if child.tag == f"{_ODF_TABLE}table-row":
            rows.append(child)
        elif child.tag == f"{_ODF_TABLE}table-header-rows" and all(row.tag == f"{_ODF_TABLE}table-row" for row in child):
            rows.extend(child)
        elif child.tag == f"{_ODF_TABLE}table-column" and _ods_shown(child, "table-column", styles):
            continue
        else:
            return [], True  # hidden columns, groups, foreign sources: do not claim literal cell locations
    return rows, False


def _ods_sheet_usable(sheet: Element, name: str, styles: _OdsStyles) -> bool:
    """A worksheet is read only when it is a table with a printable, citable name and is shown."""
    return (
        sheet.tag == f"{_ODF_TABLE}table"
        and 1 <= len(name) <= _XL_MAX_SHEET_NAME
        and name.isprintable()
        and not any(ch in name for ch in "![]|")
        and _ods_shown(sheet, "table", styles)
    )


class OdsExtractor:
    """Explicit, visible literal OpenDocument cells with worksheet/cell labels."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from an OpenDocument spreadsheet, refusing oversized input."""
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ExtractionError("oversized")
        body, partial, style_roots = _odf_body(data, _ODS_MIME, "spreadsheet")
        styles = _ods_styles(style_roots)
        lines: list[str] = []
        cells: list[tuple[str, int, str]] = []
        sizes, names, position = 0, set(), 0
        for sheet in body:
            position += sheet.tag == f"{_ODF_TABLE}table"
            name = sheet.get(f"{_ODF_TABLE}name") or ""
            if not _ods_sheet_usable(sheet, name, styles):
                partial = True
                continue
            if name.casefold() in names:
                raise ExtractionError("corrupt")
            names.add(name.casefold())
            rows, omitted = _ods_rows(sheet, styles)
            partial |= omitted
            number = 1
            for row in rows:
                repeat = _ods_repeat(row, "rows", _ODS_MAX_ROWS)
                if number + repeat - 1 > _ODS_MAX_ROWS:
                    raise ExtractionError("oversized")
                found, omitted, quoted = _ods_row(row, name, number, repeat, styles)
                partial |= omitted
                sizes += sum(len(line) + 2 for line in found)
                if sizes > MAX_TEXT_CHARS or len(lines) + len(found) > MAX_BLOCKS:
                    raise ExtractionError("oversized")
                lines.extend(found)
                cells.extend((value, position, address) for value, address in quoted)
                number += repeat
        if not lines:
            raise ExtractionError("unread_document_parts" if partial else "unreadable")
        text = "\n\n".join(lines)
        return Extracted(text, paragraph_blocks(text), unread_document_parts=partial, places=_cell_places(text, cells))


_PPT = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_PPT_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
_PPT_TARGET = re.compile(r"(?:/ppt/)?slides/slide[1-9][0-9]{0,6}\.xml\Z")
_CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_PPT_MAIN = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
_SLIDE_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
_PPT_EXTRAS = ("ppt/notesSlides/", "ppt/comments/", "ppt/media/", "ppt/charts/", "ppt/embeddings/", "ppt/diagrams/")


def _slide_paths(archive: zipfile.ZipFile) -> list[str]:
    parts = _zip_xml_part(archive, "[Content_Types].xml", f"{_CONTENT_TYPES}Types")
    declared = [node.get("ContentType") for node in parts.findall(f"{_CONTENT_TYPES}Override") if node.get("PartName") == "/ppt/presentation.xml"]
    if declared != [_PPT_MAIN]:
        raise ExtractionError("unsupported_format")
    presentation = _zip_xml_part(archive, "ppt/presentation.xml", f"{_PPT}presentation")
    relationships = _zip_xml_part(archive, "ppt/_rels/presentation.xml.rels", f"{_XL_REL}Relationships")
    targets: dict[str, str] = {}
    seen: set[str] = set()
    for relation in relationships.findall(f"{_XL_REL}Relationship"):
        key, target = relation.get("Id") or "", relation.get("Target") or ""
        if not key or key in seen:
            raise ExtractionError("corrupt")
        seen.add(key)
        if relation.get("Type") == _PPT_TYPE and relation.get("TargetMode") in (None, "Internal") and _PPT_TARGET.fullmatch(target):
            targets[key] = "ppt/" + target.removeprefix("/ppt/")
    slides = presentation.findall(f"{_PPT}sldIdLst/{_PPT}sldId")
    if len(slides) > MAX_PAGES:
        raise ExtractionError("oversized")
    paths = [targets.get(item.get(_XL_RID, ""), "") for item in slides]
    if "" in paths or len(set(paths)) != len(paths):
        raise ExtractionError("corrupt")
    return paths


def _slide_paragraph(node: Element) -> tuple[str | None, bool]:
    pieces: list[str] = []
    for child in node:
        if child.tag == f"{_DRAW}r":
            value = child.findtext(f"{_DRAW}t", "")
            if _SLIDE_UNSAFE_TEXT.search(value):
                return None, True
            pieces.append(value)
        elif child.tag == f"{_DRAW}br":
            pieces.append(" ")
        elif child.tag not in (f"{_DRAW}pPr", f"{_DRAW}endParaRPr"):
            return None, True  # dynamic fields and unusual runs are not exact visible text
    return "".join(pieces).strip() or None, False


def _slide_passages(archive: zipfile.ZipFile, path: str, number: int) -> tuple[list[str], bool]:
    root = _zip_xml_part(archive, path, f"{_PPT}sld")
    if root.get("show") not in (None, "1", "true"):
        return [], True
    tree = root.find(f"{_PPT}cSld/{_PPT}spTree")
    if tree is None:
        raise ExtractionError("corrupt")
    passages: list[str] = []
    # Masters, inherited placeholders, visual relationships and alternate content are not read.
    sidecar = path.replace("slides/", "slides/_rels/", 1) + ".rels"
    omitted = sidecar in archive.namelist()
    for item in tree:
        if item.tag in (f"{_PPT}nvGrpSpPr", f"{_PPT}grpSpPr"):
            continue
        props = item.find(f"{_PPT}nvSpPr/{_PPT}cNvPr")
        if item.tag != f"{_PPT}sp" or props is None or props.get("hidden") not in (None, "0", "false"):
            omitted = True
            continue
        for node in item.findall(f"{_PPT}txBody/{_DRAW}p"):
            value, partial = _slide_paragraph(node)
            omitted |= partial
            if value:
                prefix = f"Slide {number}: "
                room = MAX_BLOCK_CHARS - len(prefix)
                for low in range(0, len(value), room):
                    passages.append(prefix + value[low : low + room])
                    if len(passages) > MAX_BLOCKS:
                        raise ExtractionError("oversized")
    return passages, omitted


class PptxExtractor:
    """Visible text boxes from explicitly ordered PowerPoint slides in a bounded ZIP worker."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from a spreadsheet, refusing oversized or unsafe input."""
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ExtractionError("oversized")
        if data.startswith(_CFB):
            raise ExtractionError("encrypted")
        passages: list[str] = []
        numbers: list[int] = []
        size = 0
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if len(members) > MAX_ZIP_MEMBERS or _declared_xml(members) > _XL_MAX_DECLARED_XML:
                    raise ExtractionError("oversized")
                if any(member.flag_bits & 1 for member in members):
                    raise ExtractionError("encrypted")
                paths = _slide_paths(archive)
                omitted = any(member.filename.startswith(_PPT_EXTRAS) for member in members)
                for number, path in enumerate(paths, 1):
                    found, partial = _slide_passages(archive, path, number)
                    omitted |= partial
                    size += sum(len(line) + 2 for line in found)
                    if len(passages) + len(found) > MAX_BLOCKS or size > MAX_TEXT_CHARS:
                        raise ExtractionError("oversized")
                    passages.extend(found)
                    numbers += [number] * len(found)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError, NotImplementedError, RuntimeError, ParseError, DefusedXmlException):
            raise ExtractionError("corrupt") from None
        if not passages:
            raise ExtractionError("unread_document_parts" if omitted else "unreadable")
        text = "\n\n".join(passages)
        return Extracted(text, paragraph_blocks(text), unread_document_parts=omitted, places=_places(passages, "slide", numbers))


class _WordVisibleBody:
    """Drop a paragraph as one unit if any of its visible reading order is uncertain."""

    def __init__(self) -> None:
        self.paragraphs: list[str] = []
        self.numbers: list[int] = []  # each kept paragraph's place among the body's paragraphs, empty and unread ones included
        self._count = 0
        self._open: list[int] = []
        self._stack: list[tuple[list[str], bool]] = []
        self._ignored = 0
        self.omitted = False

    def _omit(self) -> None:
        self.omitted = True
        if self._stack:
            self._stack[-1] = ([], True)

    def start(self, element: Element) -> None:
        """Handle the start of an XML element, skipping ignored content and recording its text."""
        tag = element.tag
        if self._ignored:
            self._ignored += 1
        elif tag in _WORD_SKIP or tag in _WORD_PRIOR:
            self._ignored = 1
            self._omit()
        elif tag == f"{_W}p":
            self._count += 1
            self._open.append(self._count)
            self._stack.append(([], False))
        elif tag in _WORD_HIDDEN and element.attrib.get(f"{_W}val", "true").casefold() not in {"0", "false", "off"}:
            self._omit()

    def end(self, element: Element) -> None:
        """Handle the end of an XML element, clearing it to keep memory use low."""
        if self._ignored:
            self._ignored -= 1
        elif self._stack:
            self._accept_text(element)
        element.clear()

    def _accept_text(self, element: Element) -> None:
        tag = element.tag
        chunks, withheld = self._stack[-1]
        if tag == f"{_W}p":
            self._stack.pop()
            number = self._open.pop()
            if not withheld and (piece := "".join(chunks).strip()):
                self.paragraphs.append(piece)
                self.numbers.append(number)
        elif not withheld:
            if tag == f"{_W}t":
                chunks.append(element.text or "")
            elif tag == f"{_W}tab":
                chunks.append("\t")
            elif tag in (f"{_W}br", f"{_W}cr"):
                chunks.append("\n")


class DocxExtractor:
    """Word .docx (zip + hardened XML). One paragraph of the document is one block, so a citation names the paragraph. Refused, never guessed or cut:
    a password-protected file or an encrypted zip part ('encrypted'), a file that is not a valid Office zip, has no document part, declares a DTD or entity (an entity
    bomb or external entity) or has invalid XML ('corrupt'), and a part that expands beyond the text limit ('oversized')."""

    def extract(self, data: bytes) -> Extracted:
        """Extract text from a legacy Office document, refusing oversized or unsafe input."""
        if len(data) > MAX_DOCUMENT_BYTES:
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
                bodies = [member for member in members if member.filename == "word/document.xml"]
                if len(bodies) != 1:
                    raise ExtractionError("corrupt")
                info = bodies[0]
                extras = any(_DOCX_EXTRA.fullmatch(member.filename) for member in members)
                if info.file_size > MAX_TEXT_CHARS:
                    raise ExtractionError("oversized")
                with archive.open(info) as part:
                    xml = part.read(MAX_TEXT_CHARS + 1)  # the declared size is not trusted: at most one byte past the limit is ever inflated
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError, NotImplementedError, RuntimeError):
            raise ExtractionError("corrupt") from None
        if len(xml) > MAX_TEXT_CHARS:
            raise ExtractionError("oversized")
        paragraphs, omitted, numbers = self._paragraphs(xml)
        text = "\n\n".join(paragraphs)
        blocks = paragraph_blocks(text)
        if not blocks:
            raise ExtractionError("unread_document_parts" if extras or omitted else "unreadable")
        return Extracted(text, blocks, unread_document_parts=extras or omitted, places=_places(paragraphs, "paragraph", numbers))

    @staticmethod
    def _paragraphs(xml: bytes) -> tuple[list[str], bool, list[int]]:
        body = _WordVisibleBody()
        try:
            for event, element in DocxExtractor._document_events(xml):
                if event == "start":
                    body.start(element)
                else:
                    body.end(element)
        except (ParseError, DefusedXmlException):
            raise ExtractionError("corrupt") from None
        return [re.sub(r"\n[ \t\r]*\n", "\n", p) for p in body.paragraphs], body.omitted, body.numbers

    @staticmethod
    def _document_events(xml: bytes):
        events = iter(ElementTree.iterparse(io.BytesIO(xml), events=("start", "end"), forbid_dtd=True))
        first = next(events, None)
        if first is None or first[1].tag != f"{_W}document":
            raise ExtractionError("corrupt")
        return events


_MAX_PDF_FORM_DEPTH = 12
_MAX_PDF_FORMS_PER_PAGE = 128


def _invoked_object(resources, operands):
    xobjects = resources.get("/XObject") if resources is not None else None
    entry = xobjects.get_object().get(operands[0]) if xobjects and len(operands) == 1 else None
    return entry.get_object() if entry is not None else None


def _paints_unread_visuals(contents, resources, reader, form_budget, depth: int = 0) -> bool:
    """Flag non-text painting, including invoked images, vector paths and nested Forms."""
    if depth >= _MAX_PDF_FORM_DEPTH:
        return True  # unresolved deeper artwork cannot be advertised as fully searchable
    for operands, operator in contents.operations:
        if operator == b"INLINE IMAGE" or operator in _PDF_VECTOR_MARKS:
            return True
        if operator != b"Do":
            continue
        target = _invoked_object(resources, operands)
        if target is None or target.get("/Subtype") != "/Form" or next(form_budget, None) is None:
            return True  # image, unknown artwork, or a complex Form past the review budget
        from pypdf.generic import ContentStream

        form_resources = target.get("/Resources", resources)
        local = form_resources.get_object() if form_resources else None
        if _paints_unread_visuals(ContentStream(target, reader), local, reader, form_budget, depth + 1):
            return True
    return False


class PdfExtractor:
    """PDF text, one page at a time, with the page each passage is on (`pages`), so a citation names the page. Uses pypdf (the optional `pdf` extra); without it a PDF
    is reported as unsupported. Refused, never guessed or cut: a PDF that needs a password to open ('encrypted'), one pypdf cannot parse ('corrupt'), more than `MAX_PAGES` pages or
    `MAX_TEXT_CHARS` of text ('oversized'), a file with no usable text (preserve the pages needing OCR), and one still not done after `EXTRACT_SECONDS` ('timeout').
    pypdf's own log and warnings are silenced while it runs: they could carry fragments of the document."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock

    def extract(self, data: bytes) -> Extracted:
        """Extract text from a PDF file, refusing oversized input or input that is not a PDF."""
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ExtractionError("oversized")
        if not data.lstrip()[:5] == b"%PDF-":
            raise ExtractionError("corrupt")
        deadline = self._clock() + EXTRACT_SECONDS
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                texts, review, omitted = self._page_texts(data, deadline)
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
            raise ExtractionError("ocr_required", review) if review else ExtractionError("unread_document_parts" if omitted else "unreadable")
        return Extracted(
            text, blocks, pages=tuple(starts), review_pages=review, review_text_pages=tuple(n for n in review if texts[n - 1]), unread_document_parts=omitted
        )

    def _page_texts(self, data: bytes, deadline: float) -> tuple[list[str], tuple[int, ...], bool]:
        import pypdf
        from pypdf.generic import DictionaryObject

        reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
        # Many statements carry only an owner password (against printing or copying): the empty password opens them. No other password is ever tried.
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("encrypted")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractionError("oversized")
        texts: list[str] = []
        review: list[int] = []
        # Attachments, form fields and annotations are never parsed as page text.
        root_entry = reader.trailer.get("/Root")
        root = root_entry.get_object() if root_entry is not None else None
        if not isinstance(root, DictionaryObject):
            raise ExtractionError("corrupt")
        names = root.get("/Names")
        directory = names.get_object() if names is not None else None
        omitted = bool(root.get("/AcroForm") or (names is not None and (not isinstance(directory, DictionaryObject) or directory.get("/EmbeddedFiles"))))
        total = 0
        for number, page in enumerate(reader.pages, 1):
            if self._clock() > deadline:
                raise ExtractionError("timeout")
            piece = (page.extract_text() or "").replace("\x00", "")
            total += len(piece)
            if total > MAX_TEXT_CHARS:
                raise ExtractionError("oversized")
            text = piece.strip()
            omitted = omitted or bool(page.get("/Annots"))
            contents = page.get_contents()
            if contents is not None and self._needs_review(contents, page, reader, text):
                review.append(number)
            texts.append(text)
        return texts, tuple(review), omitted

    @staticmethod
    def _needs_review(contents, page, reader, text: str) -> bool:
        if not text:
            return any(operator in _PAGE_MARKS for _, operator in contents.operations)
        resources = page.get("/Resources")
        return _paints_unread_visuals(contents, resources.get_object() if resources else None, reader, iter(range(_MAX_PDF_FORMS_PER_PAGE)))


logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)  # pypdf's messages can quote the document; they are never logged


def _pdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


# the audited formats; anything else is reported as unsupported
EXTRACTORS: dict[str, Extractor] = {
    ".txt": TextExtractor(),
    ".md": TextExtractor(),
    ".docx": DocxExtractor(),
    ".odt": OdtExtractor(),
    ".xlsx": XlsxExtractor(),
    ".pptx": PptxExtractor(),
    ".odp": OdpExtractor(),
    ".ods": OdsExtractor(),
    ".csv": DelimitedTextExtractor(","),
    ".tsv": DelimitedTextExtractor("\t"),
    ".qif": RecordTextExtractor("qif"),
    ".ofx": RecordTextExtractor("ofx"),
    ".ics": RecordTextExtractor("ics"),
    ".xml": HealthExportExtractor(),
    ".zip": HealthExportExtractor(),
}
if _pdf_available():
    EXTRACTORS[".pdf"] = PdfExtractor()
