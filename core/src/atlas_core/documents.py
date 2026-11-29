"""The Core-owned document source (WP3.2): a bounded, deterministic path from a designated folder to exact evidence, with no model in it.

    designated folder --Scanner--> Extractor (bounded, stdlib only) --DocumentIndex (encrypted SQLite)--> Retriever / SourceStore --> the existing gate

* Nothing here decides who may read anything: every passage still goes through `GatedRetrieval` / `ContextBuilder` / `GatedModel`, which check the grant and the TRUSTED label
  this store reports (`StoredSource.sensitivity`). This module only produces and keeps the material, and refuses to hand out anything it cannot prove is still current.
* A file that cannot be read in full is never skipped, truncated, guessed or cited: it becomes an explicit coverage outcome (unsupported / failed, with a reason code).
* A source is current only while the bytes on disk still hash to what was indexed: a changed or deleted file is unresolvable, so its old passages can never be cited.
* Newest first means the file system's modification time. A date found inside a document is kept separately (`created`) and never replaces it.
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import threading
import time
import unicodedata
import warnings
import zipfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from xml.etree import ElementTree

from kit.db import connect

from .access import AccessCheck
from .evidence import StoredSource, sha256_text
from .evidence import dated as _dated
from .policy import PermissionRevoked
from .rules import Rules, load_rules

MAX_BYTES = 2_000_000  # a larger file is 'oversized': it is reported, never truncated
MAX_BLOCK_CHARS = 1_200  # a longer paragraph is split into several blocks, each its own exact locator
MAX_BLOCKS = 5_000  # a document that would need more blocks is 'oversized' (a parser bomb is refused, not cut)
MAX_FILES = 20_000  # a folder with more files is scanned only that far and says so: coverage is never complete
MIN_FREE_BYTES = 64 * 1024 * 1024  # below this much free disk, indexing pauses (and says so) instead of failing halfway
RESULT_LIMIT = 8
FETCH_CHUNK = 500  # keys per query (well under SQLite's limit on bound parameters)
MIN_WORD = 2  # words shorter than this are neither indexed nor searched (except one character of an unspaced script: see _indexable)
SCHEMA_VERSION = (
    5  # 2: the postings table (term -> document) that keeps search from reading every document; 3: unspaced scripts indexed as bigrams; 4: page starts (PDF);
)
# 5: unspaced scripts also indexed by single character, text matched in NFKC form, and the folder-arrival journal and snapshot (UC-039)
MAX_TEXT_CHARS = 4 * MAX_BYTES  # more extracted text than this from a (compressed) file is 'oversized': a decompression bomb is refused, not cut
MAX_PAGES = 2_000  # a PDF with more pages is 'oversized'
MAX_ZIP_MEMBERS = 2_000  # an Office file listing more parts is 'corrupt' (a zip bomb or not an Office file)
EXTRACT_SECONDS = 20.0  # a PDF still not extracted after this long is refused as 'timeout' (checked between pages), so one file can never hold the index up
_BREAK = re.compile(r"\n[ \t\r]*\n")  # a blank line ends a paragraph


# A word is letters and digits plus the combining marks that belong to a letter (Python's \w leaves these out, which cut Hindi, Thai, Hebrew-with-points and Arabic-with-vowels
# words into fragments). The Devanagari danda (U+0964, U+0965) is punctuation, not a word character.
def _tokens(text: str) -> list[str]:
    """Words, with every run of an unspaced script (Han, Hiragana, Katakana, Hangul) turned into its overlapping two-character pieces AND its
    single characters: those scripts write a whole sentence without a space, so a word-character match would make it one unfindable token, and a
    one-character word (a single kanji such as 本 or 猫) is common. The text is compared in its compatibility form (NFKC), so full-width Latin
    letters and digits and half-width katakana match their ordinary forms; only matching uses this form, never a cited span."""
    out: list[str] = []
    for word in _WORD.findall(unicodedata.normalize("NFKC", text).lower()):
        for part in _UNSPACED_SPLIT.split(word):
            if not part:
                continue
            if _UNSPACED.fullmatch(part):
                out.extend(part[i : i + 2] for i in range(len(part) - 1))
                out.extend(part)  # UC-L26: each character as well, so a one-character query word is found
            else:
                out.append(part)
    return out


def _indexable(word: str) -> bool:
    """A word long enough to index and search: two characters or more, or a single character of an unspaced script (a whole word there)."""
    return len(word) >= MIN_WORD or bool(_UNSPACED.fullmatch(word))


def _query_words(query: str) -> list[str]:
    """The query's searchable words. An unspaced run of two or more characters is searched by its two-character pieces only (its single characters
    would match far more than the phrase); a run of one character is searched as that character."""
    out: list[str] = []
    for word in _WORD.findall(unicodedata.normalize("NFKC", query).lower()):
        for part in _UNSPACED_SPLIT.split(word):
            if not part:
                continue
            if _UNSPACED.fullmatch(part) and len(part) > 1:
                out.extend(part[i : i + 2] for i in range(len(part) - 1))
            else:
                out.append(part)
    return [w for w in out if _indexable(w)]


_UNSPACED_CHARS = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af\u31f0-\u31ff\uff66-\uff9f"
_UNSPACED = re.compile(f"[{_UNSPACED_CHARS}]+")
_UNSPACED_SPLIT = re.compile(f"([{_UNSPACED_CHARS}]+)")


_WORD = re.compile(
    r"[\w\u0300-\u036f\u0483-\u0489\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06dc\u0900-\u0963\u0966-\u0dff\u0e00-\u0e7f\u0f00-\u0fff\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff]+"
)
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
    """Word .docx (zip + XML, standard library only). One paragraph of the document is one block, so a citation names the paragraph. Refused, never guessed or cut:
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
        if re.search(rb"<!(?:DOCTYPE|ENTITY)", xml, re.IGNORECASE):
            raise ExtractionError("corrupt")
        out: list[str] = []
        stack: list[list[str]] = []
        try:
            for event, element in ElementTree.iterparse(io.BytesIO(xml), events=("start", "end")):  # noqa: S314 - a DTD or entity was refused above, so no entity is ever expanded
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
        except ElementTree.ParseError:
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


@dataclass(frozen=True)
class Found:
    rel_path: str
    size: int
    mtime: float | None  # None: the file system gave no usable time (counted in coverage; ordered after every file that has one)
    kind: str  # "file" or a refusal code (symlink_refused)


def race_safe_platform() -> bool:
    """Descriptor-relative, no-follow traversal is the only way to keep a file outside the root unreachable while the tree changes under us; without it the scanner refuses to run."""
    return hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd and os.scandir in os.supports_fd


_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
_FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


class Scanner:
    """Reads only below one designated root. Every directory and file is opened RELATIVE TO THE ALREADY-OPEN PARENT descriptor with no-follow flags, so a link planted on any
    component (also between a check and the open) cannot lead outside the root: the open fails and the item is reported. A file above the size limit is refused, never cut."""

    def __init__(self, root: Path, max_files: int = MAX_FILES, *, guard: Callable[[], None]) -> None:
        self._guard = guard  # called immediately before EVERY directory open, listing and file open; it raises when access is no longer current. There is no way to scan without one.
        if not race_safe_platform():
            raise RuntimeError("this platform cannot guarantee race-free, root-confined reads; the document source is disabled")
        self.root, self._max_files = root.resolve(), max_files
        self.stat_time: Callable[[os.stat_result], float | None] = lambda st: st.st_mtime  # tests replace it to simulate a missing timestamp
        self.seam: Callable[[str, str], None] | None = (
            None  # tests: called before and after each component is opened, to change the tree at exactly that moment
        )

    def _open_dir(self, parts: tuple[str, ...]) -> int:
        self._guard()
        fd = os.open(self.root, _DIR_FLAGS)
        try:
            for part in parts:
                if self.seam is not None:
                    self.seam("before", part)
                self._guard()  # after any hook, immediately before the open
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)  # directory only, never a link
                os.close(fd)
                fd = child
                if self.seam is not None:
                    self.seam("after", part)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _classify(self, entry: os.DirEntry[str], rel: str) -> Found | None:
        """What one directory entry is. None for a sub-directory (it is walked); an unreadable entry is raised as OSError by the caller's guard."""
        if entry.is_symlink():
            return Found(rel, 0, None, "symlink_refused")
        if entry.is_dir(follow_symlinks=False):
            return None
        if entry.is_file(follow_symlinks=False):
            st = entry.stat(follow_symlinks=False)
            return Found(rel, st.st_size, self.stat_time(st), "file")
        return Found(rel, 0, None, "unsupported_entry")  # a device, socket or pipe: reported, never opened

    def _listing(self, parts: tuple[str, ...]) -> list[tuple[str, Found | None]]:
        """Each entry of one directory as (name, Found or None for a sub-directory). Entries are classified while the directory descriptor is still open; an entry that cannot be
        examined becomes a failed item instead of being lost."""
        fd = self._open_dir(parts)
        out: list[tuple[str, Found | None]] = []
        try:
            self._guard()
            with os.scandir(fd) as entries:
                for entry in sorted(entries, key=lambda e: e.name):
                    rel = "/".join((*parts, entry.name))
                    try:
                        out.append((entry.name, self._classify(entry, rel)))
                    except OSError:
                        out.append((entry.name, Found(rel, 0, None, "unreadable_entry")))
        finally:
            os.close(fd)
        return out

    def walk(self) -> tuple[list[Found], bool]:
        """Every item below the root (breadth first, sorted, so the result is deterministic) and whether the walk was cut off by the file limit. A directory or an entry that
        cannot be read is NOT dropped: it becomes a failed item (`unreadable_directory` / `unreadable_entry`), so the scan can never look complete when part of the tree was not inspected."""
        found: list[Found] = []
        queue: list[tuple[str, ...]] = [()]
        while queue:
            parts = queue.pop(0)
            try:
                entries = self._listing(parts)
            except OSError:
                found.append(Found("/".join(parts) or ".", 0, None, "unreadable_directory"))
                continue
            for name, item in entries:
                if len(found) >= self._max_files:
                    return found, True
                if item is None:
                    queue.append((*parts, name))
                else:
                    found.append(item)
        return found, False

    def read(self, rel_path: str) -> bytes:
        """The bytes of one regular file, or ExtractionError. No absolute path, no '..', no link on ANY component (checked by the open itself, not beforehand), and at most MAX_BYTES
        (a bigger file is oversized, not truncated)."""
        pure = PurePosixPath(rel_path)
        parts = pure.parts
        if not parts or pure.is_absolute() or ".." in parts or "\x00" in rel_path:
            raise ExtractionError("unreadable")
        try:
            parent = self._open_dir(parts[:-1])
            try:
                self._guard()  # the final check: after every hook and directory step, immediately before the file is opened
                fd = os.open(parts[-1], _FILE_FLAGS, dir_fd=parent)
            finally:
                os.close(parent)
            with os.fdopen(fd, "rb") as handle:
                if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                    raise ExtractionError("unreadable")
                data = handle.read(MAX_BYTES + 1)
        except OSError:
            raise ExtractionError("unreadable") from None
        if len(data) > MAX_BYTES:
            raise ExtractionError("oversized")
        return data


def source_id_for(rel_path: str) -> str:
    """An opaque identifier that carries none of the file's name or content (the contract's Opaque pattern)."""
    return "d" + hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:24]


def iso_utc(epoch: float | None) -> str | None:
    """A stored modification time or message date as an ISO-8601 UTC timestamp; None when there is none (never guessed)."""
    if epoch is None:
        return None
    return datetime.fromtimestamp(float(epoch), tz=UTC).isoformat().replace("+00:00", "Z")


def terms(query: str) -> list[str]:
    return sorted(set(_query_words(query)))


# -- the folder-arrival watcher (UC-039): what changed in the folder since Atlas last looked ------------------------------------------------------------------
ARRIVAL_BATCH = 50  # journal entries applied per step: a burst is taken in a bounded batch at a time, never in one long hold


@dataclass(frozen=True)
class Change:
    """One change in the designated folder: names, sizes and times only, never content. `change` is added, changed or removed."""

    rel_path: str
    change: str
    size: int
    mtime: float | None
    kind: str


Snapshot = dict[str, tuple[int, float | None, str]]  # rel_path -> (size, mtime, kind) as last recorded


class ChangeFeed(Protocol):
    """Where the watcher learns what changed since it last looked: (changes, the feed's own new cursor, whether the listing was cut off). The portable feed
    lists the folder and compares it with the stored snapshot; a platform event stream (FSEvents on macOS, with its event id as the cursor) can stand behind
    the same interface. Every feed reads names, sizes and times only, through the guarded scanner."""

    def changes(self, known: Snapshot, cursor: str | None) -> tuple[list[Change], str | None, bool]: ...


def diff_snapshot(known: Snapshot, found: Sequence[Found], cut_off: bool) -> list[Change]:
    """The changes that turn `known` into what was found: additions and changes in listing order, then removals in name order. Nothing is taken as removed
    when the listing was cut off, nor below a directory that could not be read (absence there is not evidence of removal)."""
    out: list[Change] = []
    seen: set[str] = set()
    for item in found:
        seen.add(item.rel_path)
        before, now = known.get(item.rel_path), (item.size, item.mtime, item.kind)
        if before is None or tuple(before) != now:
            out.append(Change(item.rel_path, "added" if before is None else "changed", item.size, item.mtime, item.kind))
    blind = tuple(f"{f.rel_path}/" for f in found if f.kind == "unreadable_directory")
    if cut_off or any(f.rel_path == "." and f.kind == "unreadable_directory" for f in found):
        return out
    out += [Change(rel, "removed", 0, None, known[rel][2]) for rel in sorted(set(known) - seen) if not (blind and rel.startswith(blind))]
    return out


class SnapshotFeed:
    """The portable feed: one guarded listing of the folder, compared with the snapshot. It keeps no cursor of its own (the snapshot is the cursor)."""

    def __init__(self, scanner: Scanner) -> None:
        self._scanner = scanner

    def changes(self, known: Snapshot, cursor: str | None) -> tuple[list[Change], str | None, bool]:
        found, cut_off = self._scanner.walk()
        return diff_snapshot(known, found, cut_off), None, cut_off


TRIAGE_LIMIT = 200
FORMAT_OF = {".pdf": "pdf", ".docx": "docx", ".txt": "text", ".md": "markdown"}
# an internal reason as the contract's code: a link, a device or an entry that could not be examined is 'extraction_failed' (it was not read), never a new free-text reason
TRIAGE_REASON = {
    "unsupported_format": "unsupported_format",
    "encrypted": "encrypted",
    "corrupt": "corrupt",
    "oversized": "too_large",
    "timeout": "timeout",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
  rel_path TEXT PRIMARY KEY, source_id TEXT UNIQUE NOT NULL, status TEXT NOT NULL, reason TEXT, content_sha TEXT, size INTEGER NOT NULL,
  mtime REAL, created TEXT, text TEXT, blocks TEXT, seen_gen INTEGER NOT NULL DEFAULT 0, pages TEXT);
CREATE INDEX IF NOT EXISTS docs_order ON docs (status, mtime DESC, rel_path);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS arrivals (seq INTEGER PRIMARY KEY AUTOINCREMENT, rel_path TEXT NOT NULL, change TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watch_snapshot (rel_path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL, kind TEXT NOT NULL);
"""
POSTINGS_DDL = """
CREATE TABLE IF NOT EXISTS postings (term TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY (term, key)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_key ON postings (key);
"""


class IndexStore:
    """The plumbing the two local indexes (documents, mail) share: a lock, an optional test hook, a key/value `meta` table and one transaction helper. A subclass sets `_conn`
    (an encrypted connection opened with explicit transactions) and `_lock`."""

    _conn: Any
    _lock: threading.RLock
    hook: Callable[[str], None] | None = None
    _write_guard: Callable[[], None] | None = None  # the access check that must pass INSIDE every write (see _transaction)

    def _hit(self, name: str) -> None:
        if self.hook is not None:
            self.hook(name)

    def pause_growth(self, reason: str) -> None:
        """Stop taking in new items and say why (coverage shows `paused`). Nothing already indexed is touched, and the next `run` clears the pause. Used when the disk is nearly full."""
        with self._lock:
            self._transaction(lambda: self._set_meta("paused", reason))

    def _meta(self, key: str, default: str = "") -> str:
        row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def _set_meta(self, key: str, value: str) -> None:
        self._conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))

    # -- the term index: which documents contain a word, so a search reads only those ----------------------------------------------------------------------
    def _post(self, key: str, text: str) -> None:
        """Record the words of one indexed text (inside the caller's transaction, replacing any earlier record of that key)."""
        self._conn.execute("DELETE FROM postings WHERE key=?", (key,))
        self._conn.executemany("INSERT OR IGNORE INTO postings (term, key) VALUES (?,?)", [(w, key) for w in {w for w in _tokens(text) if _indexable(w)}])

    def _prepare_postings(self, texts: Callable[[], Iterable[tuple[str, str]]]) -> None:
        """Create the term table; an index written before it existed is filled from what it already holds (one transaction)."""
        with self._lock:
            self._conn.executescript(POSTINGS_DDL)
            if self._conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    self._conn.execute("DELETE FROM postings")
                    for key, text in texts():
                        self._post(key, text)
                    self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                    self._conn.execute("COMMIT")
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise

    def _bounds(self, words: Sequence[str]) -> list[tuple[str, int]]:
        """(key, number of the query words the document contains) for every document that contains at least one, most first. The count is an upper bound on any one passage's hits."""
        marks = ",".join("?" for _ in words)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT key, count(*) AS n FROM postings WHERE term IN ({marks}) GROUP BY key ORDER BY n DESC, key", list(words)
            ).fetchall()
        return [(r["key"], r["n"]) for r in rows]

    def _rank(
        self,
        words: Sequence[str],
        fetch: Callable[[list[str]], list[Any]],
        passages_of: Callable[[Any], Iterable[dict[str, Any]]],
        order: Callable[[Any], tuple[Any, ...]],
        verify: Callable[[str], bool],
    ) -> list[dict[str, Any]]:
        """The best `RESULT_LIMIT` verified passages: most query words first, then `order` (newest first), then position. Documents are examined in groups from the most promising
        down, and the search stops as soon as the best passages found so far have more hits than any remaining group could reach, so a common word never makes it read everything.
        The result is exactly what ranking every passage of every document would give."""
        bounds = self._bounds(words)
        scored: list[tuple[Any, ...]] = []
        verified: dict[str, bool] = {}
        start = 0
        while start < len(bounds):
            end = start
            while end < len(bounds) and bounds[end][1] == bounds[start][1]:
                end += 1
            for row in fetch([key for key, _ in bounds[start:end]]):
                for number, passage in enumerate(passages_of(row)):
                    found = set(_tokens(passage["text"]))
                    hits = sum(1 for w in words if w in found)
                    if hits:
                        scored.append((-hits, *order(row), number, passage))
            start = end
            best: list[tuple[Any, ...]] = []
            for item in sorted(scored, key=lambda s: s[:-1]):
                sid = item[-1]["evidence"]["source_id"]
                if sid not in verified:
                    verified[sid] = verify(sid)  # re-checked against the source itself, once per document
                if verified[sid]:
                    best.append(item)
                if len(best) >= RESULT_LIMIT:
                    break
            remaining = bounds[start][1] if start < len(bounds) else 0
            if len(best) >= RESULT_LIMIT and -best[-1][0] > remaining:
                break
        return [item[-1] for item in best] if bounds else []

    def _transaction(self, body: Callable[[], None], *, guarded: bool = True) -> None:
        """One atomic write. Unless `guarded=False` (only the purge that a revocation triggers), access is checked again while the index lock is held and immediately before the
        transaction begins, so material read or listed before a revocation can never be written after it: a concurrent purge either runs after this write and clears it, or a
        completed revocation makes the check fail and nothing is written."""
        with self._lock:
            if guarded and self._write_guard is not None:
                self._write_guard()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                body()
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise


class DocumentIndex(IndexStore):
    """The encrypted, restart-safe index of one designated folder. Every document's state change (and its text) commits as ONE transaction, so a crash leaves each document
    either as it was or fully in its new state; re-running any step is harmless (same bytes -> same result)."""

    def __init__(
        self, path: Path, key: str | None, root: Path, source_type: str, rules: Rules | None = None, sensitivity: str | None = None, *, access: AccessCheck
    ) -> None:
        rules = rules or load_rules()
        label = sensitivity or rules.sensitivity_of(source_type)
        if label not in rules.raw["sensitivity_order"]:
            raise ValueError("unknown sensitivity")
        self.source_type, self.label, self._access = source_type, label, access
        self.scanner = Scanner(root, guard=self._require)
        self._write_guard = self._require
        self.hook: Callable[[str], None] | None = None  # tests: called at each boundary; an exception inside a transaction rolls it back (a simulated crash)
        self.free_bytes: Callable[[], int] = lambda: shutil.disk_usage(path.parent).free
        self.cancelled = threading.Event()
        self.feed: ChangeFeed | None = None  # UC-039: where arrivals are learned; None is the portable snapshot feed over this index's scanner
        self._watch_lock = threading.Lock()  # one detection or application at a time; the index lock is NOT held while the folder is listed
        self._lock = threading.RLock()
        self._conn = connect(path, key)
        try:  # ATLAS-CORE-084: a constructor that fails after acquiring its connection closes it here, at the acquisition site
            self._conn.isolation_level = None
            with self._lock:
                self._conn.executescript(_SCHEMA)
                if self._conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                    raise ValueError("newer index than this code understands")
                if "pages" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(docs)")}:
                    self._conn.execute(
                        "ALTER TABLE docs ADD COLUMN pages TEXT"
                    )  # schema 3 -> 4: one atomic statement; a file it had judged unsupported is re-judged at the next scan
            self._prepare_postings(lambda: ((r["rel_path"], r["text"]) for r in self._conn.execute("SELECT rel_path, text FROM docs WHERE status='indexed'")))
        except BaseException:
            self._conn.close()
            raise

    def close(self) -> None:
        self._conn.close()

    # -- plumbing ----------------------------------------------------------------------------------------------------------------------------

    # -- scanning: what is in the folder now (cheap: names and times only) ------------------------------------------------------------------------
    def _require(self) -> None:
        """Nothing is scanned, indexed, searched or read unless the owner's grant AND the platform permission are current right now (checked again at every use)."""
        if not self._access.permitted(self.source_type):
            raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])

    def scan(self) -> None:
        """Record what the folder holds now. New or changed files become pending (their old text is dropped at once: a changed file is never answered from its old text),
        files that disappeared are forgotten, and the scan counts as complete only when this whole step has committed."""
        self._require()
        with self._lock:
            self._transaction(lambda: self._set_meta("scan_state", "running"))
            self._hit("scan:begin")
            found, cut_off = self.scanner.walk()
            gen = int(self._meta("generation", "0")) + 1
            self._transaction(lambda: self._apply_scan(found, cut_off, gen))

    def _apply_scan(self, found: list[Found], cut_off: bool, gen: int) -> None:
        for item in found:
            self._note_file(item, gen)
        self._hit("scan:mid")
        self._conn.execute("DELETE FROM postings WHERE key IN (SELECT rel_path FROM docs WHERE seen_gen < ?)", (gen,))
        self._conn.execute("DELETE FROM docs WHERE seen_gen < ?", (gen,))  # a source that is gone is gone: its text and passages with it
        self._set_meta("generation", str(gen))
        self._set_meta("scan_cut_off", "1" if cut_off else "0")
        self._set_meta("scan_state", "done")

    def _note_file(self, item: Found, gen: int) -> None:
        row = self._conn.execute("SELECT status, size, mtime FROM docs WHERE rel_path=?", (item.rel_path,)).fetchone()
        status, reason = ("pending", None)
        if item.kind != "file":
            status, reason = "failed", item.kind
        elif EXTRACTORS.get(PurePosixPath(item.rel_path).suffix.lower()) is None:
            status, reason = "unsupported", "unsupported_format"
        if row is not None and (row["size"], row["mtime"]) == (item.size, item.mtime) and row["status"] in ("indexed", status):
            self._conn.execute("UPDATE docs SET seen_gen=? WHERE rel_path=?", (gen, item.rel_path))
            return  # unchanged since it was last indexed (or last judged): nothing to redo
        self._conn.execute("DELETE FROM postings WHERE key=?", (item.rel_path,))  # a changed file is answered from nothing until it is indexed again
        self._conn.execute(
            "INSERT OR REPLACE INTO docs (rel_path, source_id, status, reason, size, mtime, seen_gen) VALUES (?,?,?,?,?,?,?)",
            (item.rel_path, source_id_for(item.rel_path), status, reason, item.size, item.mtime, gen),
        )

    # -- the folder-arrival watcher (UC-039): a durable journal of what changed, applied a bounded batch at a time ---------------------------------------
    def watch_arrivals(self, max_events: int = ARRIVAL_BATCH) -> dict[str, int]:
        """One watcher step: learn what changed since the last look, then apply at most `max_events` journal entries. The new and changed files become
        pending (indexed by `run`, newest first, a slice at a time); a removed file is forgotten with its text. Returns counts only."""
        return {"detected": self.detect_arrivals(), "applied": self.apply_arrivals(max_events)}

    def detect_arrivals(self) -> int:
        """Ask the feed what changed against the stored snapshot and record each change as ONE journal entry, in the same transaction that moves the
        snapshot forward: a crash before the commit records nothing (the next look finds the same changes again), and after it each change is in the
        journal exactly once (the next look no longer sees it). Access is checked before anything is listed; the index lock is not held while listing."""
        self._require()
        with self._watch_lock:
            with self._lock:
                known: Snapshot = {r["rel_path"]: (int(r["size"]), r["mtime"], r["kind"]) for r in self._conn.execute("SELECT * FROM watch_snapshot")}
                cursor = self._meta("feed_cursor") or None
            changes, new_cursor, cut_off = (self.feed or SnapshotFeed(self.scanner)).changes(known, cursor)
            self._hit("arrival:listed")

            def record() -> None:
                for c in changes:
                    self._conn.execute(
                        "INSERT INTO arrivals (rel_path, change, size, mtime, kind) VALUES (?,?,?,?,?)", (c.rel_path, c.change, c.size, c.mtime, c.kind)
                    )
                    if c.change == "removed":
                        self._conn.execute("DELETE FROM watch_snapshot WHERE rel_path=?", (c.rel_path,))
                    else:
                        self._conn.execute(
                            "INSERT OR REPLACE INTO watch_snapshot (rel_path, size, mtime, kind) VALUES (?,?,?,?)", (c.rel_path, c.size, c.mtime, c.kind)
                        )
                self._hit("arrival:recorded")  # a failure here rolls the whole look back
                self._set_meta("feed_cursor", new_cursor or "")
                self._set_meta("scan_cut_off", "1" if cut_off else "0")
                self._set_meta("scan_state", "done")

            self._transaction(record)
            return len(changes)

    def apply_arrivals(self, max_events: int = ARRIVAL_BATCH) -> int:
        """Apply the oldest unapplied journal entries, at most `max_events`, each in its own transaction that also advances the durable cursor and drops the
        entry: after a restart the entries not yet applied are replayed, each exactly once. Access is checked again before every entry, so a withdrawal stops
        the batch before the next file is touched. Returns how many were applied."""
        self._require()
        applied = 0
        with self._watch_lock:
            with self._lock:
                cursor = int(self._meta("arrival_cursor", "0"))
                rows = self._conn.execute("SELECT * FROM arrivals WHERE seq > ? ORDER BY seq LIMIT ?", (cursor, max(max_events, 0))).fetchall()
            for row in rows:
                self._require()
                self._hit("arrival:before")
                self._transaction(functools.partial(self._apply_arrival, row))
                applied += 1
        return applied

    def _apply_arrival(self, row: Any) -> None:
        if row["change"] == "removed":
            self._conn.execute("DELETE FROM postings WHERE key=?", (row["rel_path"],))
            self._conn.execute("DELETE FROM docs WHERE rel_path=?", (row["rel_path"],))  # a source that is gone is gone: its text and passages with it
        else:
            self._note_file(Found(row["rel_path"], int(row["size"]), row["mtime"], row["kind"]), int(self._meta("generation", "0")))
        self._hit("arrival:mid_commit")
        self._set_meta("arrival_cursor", str(row["seq"]))
        self._set_meta("arrivals_applied", str(int(self._meta("arrivals_applied", "0")) + 1))
        self._conn.execute("DELETE FROM arrivals WHERE seq <= ?", (row["seq"],))

    def arrivals_queued(self) -> int:
        """How many noticed changes are not yet applied (a count only)."""
        with self._lock:
            return int(self._conn.execute("SELECT count(*) AS n FROM arrivals").fetchone()["n"])

    # -- indexing: extract and store, a bounded slice at a time, newest first ------------------------------------------------------------------------
    def run(self, max_docs: int = 10) -> dict[str, Any]:
        """Index at most `max_docs` pending documents, newest first, then return, so an interactive request is never queued behind a whole ingestion. Stops early, saying
        so, when cancelled or when the disk is nearly full; neither fails a document."""
        self._require()
        done = 0
        with self._lock:
            self._set_pause(None)
        for rel_path in self._pending(max_docs):
            self._require()  # withdrawn or lost between two documents: the next one is not touched
            if self.cancelled.is_set():
                self._set_pause("cancelled")
                break
            if self.free_bytes() < MIN_FREE_BYTES:
                self._set_pause("disk_pressure")
                break
            self._index_one(rel_path)
            done += 1
        return {"indexed_now": done, **self.coverage()}

    def _set_pause(self, reason: str | None) -> None:
        with self._lock:
            self._transaction(lambda: self._set_meta("paused", reason or ""))

    def _pending(self, limit: int) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT rel_path FROM docs WHERE status='pending' ORDER BY (mtime IS NULL), mtime DESC, rel_path LIMIT ?", (limit,)
            ).fetchall()
        return [r["rel_path"] for r in rows]

    def _index_one(self, rel_path: str) -> None:
        self._hit("doc:before")
        status, reason, data = "indexed", None, None
        extracted: Extracted | None = None
        try:
            raw = self.scanner.read(rel_path)
            extractor = EXTRACTORS.get(PurePosixPath(rel_path).suffix.lower())
            if extractor is None:
                raise ExtractionError("unsupported_format")
            extracted = extractor.extract(raw)
            data = hashlib.sha256(raw).hexdigest()
        except ExtractionError as error:
            status, reason = ("unsupported" if error.reason == "unsupported_format" else "failed"), error.reason
        self._hit("doc:extracted")
        self._transaction(lambda: self._store(rel_path, status, reason, data, extracted))
        self._hit("doc:after_commit")

    def _store(self, rel_path: str, status: str, reason: str | None, content_sha: str | None, extracted: Extracted | None) -> None:
        text = json_blocks = created = pages = None
        if extracted is not None:
            text, json_blocks, created = extracted.text, json.dumps(extracted.blocks), extracted.created
            pages = json.dumps(extracted.pages) if extracted.pages else None
        changed = self._conn.execute(
            "UPDATE docs SET status=?, reason=?, content_sha=?, text=?, blocks=?, created=?, pages=? WHERE rel_path=? AND status='pending'",
            (status, reason, content_sha, text, json_blocks, created, pages, rel_path),
        ).rowcount
        if changed and text is not None:
            self._post(rel_path, text)
        self._hit("doc:mid_commit")

    # -- the owner revokes the designation: nothing stays behind ------------------------------------------------------------------------------------
    def purge(self) -> None:
        """Drop every indexed text, passage and status. Used when the source is revoked or re-designated: a new grant starts from an empty index and a fresh scan."""

        def wipe() -> None:
            self._conn.execute("DELETE FROM docs")
            self._conn.execute("DELETE FROM postings")
            self._conn.execute("DELETE FROM arrivals")  # the watcher's journal and snapshot go too: a new grant starts from nothing
            self._conn.execute("DELETE FROM watch_snapshot")
            self._conn.execute("DELETE FROM meta")

        self._transaction(wipe, guarded=False)  # the purge is what a revocation triggers: it must always be able to run

    # -- coverage: what was searched, and what was not --------------------------------------------------------------------------------------------------
    def coverage(self) -> dict[str, Any]:
        with self._lock:
            counts = {r["status"]: r["n"] for r in self._conn.execute("SELECT status, count(*) AS n FROM docs GROUP BY status")}
            reasons = {r["reason"]: r["n"] for r in self._conn.execute("SELECT reason, count(*) AS n FROM docs WHERE reason IS NOT NULL GROUP BY reason")}
            failed_reasons = {
                r["reason"]: r["n"]
                for r in self._conn.execute("SELECT reason, count(*) AS n FROM docs WHERE status='failed' AND reason IS NOT NULL GROUP BY reason")
            }
            missing = self._conn.execute("SELECT count(*) AS n FROM docs WHERE mtime IS NULL AND status != 'failed'").fetchone()["n"]
            newest = self._conn.execute("SELECT max(mtime) AS t FROM docs WHERE status='indexed'").fetchone()["t"]
            queued = int(self._conn.execute("SELECT count(*) AS n FROM arrivals").fetchone()["n"])
            scan_done = (
                self._meta("scan_state") == "done" and self._meta("scan_cut_off") != "1" and queued == 0
            )  # an arrival noticed but not yet applied means the index does not yet reflect the folder
            paused = self._meta("paused") or None
        out = {
            "total": sum(counts.values()),
            "searched": counts.get("indexed", 0),
            "pending": counts.get("pending", 0),
            "unsupported": counts.get("unsupported", 0),
            "failed": counts.get("failed", 0),
            "missing_timestamps": missing,
            "reasons": reasons,
            "failed_reasons": failed_reasons,
            "scan_complete": scan_done,
            "paused": paused,
            "arrivals_queued": queued,
            "newest_ts": None if newest is None else float(newest),  # seconds since the epoch, UTC: compared as numbers, formatted only for display
        }
        out["complete"] = scan_done and paused is None and out["pending"] == 0 and out["unsupported"] == 0 and out["failed"] == 0
        return out

    def fingerprints(self) -> dict[str, tuple[str, str | None]] | None:
        """UC-005: every indexed item's content hash and modification time, by source id (no content). None while this source is not permitted."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            rows = self._conn.execute("SELECT source_id, content_sha, mtime FROM docs WHERE status='indexed'").fetchall()
        return {r["source_id"]: (str(r["content_sha"]), _dated(r["mtime"])) for r in rows}

    # -- triage: which files could not be read, and why (codes only, never a name or any content) ------------------------------------------------------
    def unreadable(self, limit: int = TRIAGE_LIMIT) -> tuple[list[dict[str, Any]], bool]:
        """Each file the index could not read (failed or unsupported), as its opaque id, a format code from its extension, its reason code, size and modification time;
        and whether there were more than `limit`. Nothing of its name or content is returned. Empty unless access is current right now."""
        if not self._access.permitted(self.source_type):
            return [], False
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id, rel_path, reason, size, mtime FROM docs WHERE status IN ('failed','unsupported') ORDER BY (mtime IS NULL), mtime DESC, source_id LIMIT ?",
                (limit + 1,),
            ).fetchall()
        items = [
            {
                "file_id": r["source_id"],
                "format": FORMAT_OF.get(PurePosixPath(r["rel_path"]).suffix.lower(), "other"),
                "reason_code": TRIAGE_REASON.get(r["reason"] or "", "extraction_failed"),
                "size_bytes": int(r["size"]),
                "modified": iso_utc(r["mtime"]),
            }
            for r in rows[:limit]
        ]
        return items, len(rows) > limit

    # -- the source store: what a citation is checked against ------------------------------------------------------------------------------------------
    def get(self, source_id: str) -> StoredSource | None:
        """The source as it was indexed, but only while the file on disk still has exactly the indexed bytes. Changed, deleted, replaced by a link or unreadable: None (fail closed)."""
        if not self._access.permitted(self.source_type):
            return None  # not permitted now: no stored text and no byte on disk is touched
        with self._lock:
            row = self._conn.execute("SELECT * FROM docs WHERE source_id=? AND status='indexed'", (source_id,)).fetchone()
        if row is None or not self._current(row):
            return None
        return StoredSource(
            row["source_id"],
            self.source_type,
            row["text"],
            page_starts=tuple(json.loads(row["pages"] or "[]")),
            blocks=tuple((a, b) for a, b in json.loads(row["blocks"])),
            sensitivity=self.label,
            dated=_dated(row["mtime"]),
            form=FORMAT_OF.get(PurePosixPath(row["rel_path"]).suffix.lower(), "other"),
        )

    def _current(self, row: Any) -> bool:
        try:
            return hashlib.sha256(self.scanner.read(row["rel_path"])).hexdigest() == row["content_sha"]
        except (ExtractionError, PermissionRevoked):
            return False  # unreadable, changed, or access ended just now: not a current source

    # -- the retriever: a ranked search over what is indexed so far -------------------------------------------------------------------------------------
    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        """Passages (one block each, exact span and locator) from the indexed documents, best match first, newest first among equals. Only for this index's own source type.
        Documents that changed on disk since they were indexed are skipped, never answered from their old text."""
        words = terms(query)
        if source_type != self.source_type or not words:
            return []
        self._require()
        return self._rank(
            words, self._fetch, self._block_passages, lambda row: (-(row["mtime"] or 0.0), row["rel_path"]), lambda sid: self.get(sid) is not None
        )

    def _fetch(self, keys: list[str]) -> list[Any]:
        rows: list[Any] = []
        with self._lock:
            for at in range(0, len(keys), FETCH_CHUNK):
                part = keys[at : at + FETCH_CHUNK]
                rows += self._conn.execute(f"SELECT * FROM docs WHERE status='indexed' AND rel_path IN ({','.join('?' for _ in part)})", part).fetchall()
        return rows

    def _block_passages(self, row: Any) -> Iterator[dict[str, Any]]:
        pages = json.loads(row["pages"] or "[]")
        for number, (start, end) in enumerate(json.loads(row["blocks"])):
            yield self._passage(row, number, start, end, bisect.bisect_right(pages, start) if pages else None)

    def _indexed(self) -> Iterator[Any]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM docs WHERE status='indexed' ORDER BY (mtime IS NULL), mtime DESC, rel_path").fetchall()
        return iter(rows)

    def _passage(self, row: Any, number: int, start: int, end: int, page: int | None = None) -> dict[str, Any]:
        """One passage. A PDF passage is cited by its page (1-based), any other by its block (a .docx block is one paragraph)."""
        evidence = {
            "source_id": row["source_id"],
            "source_type": self.source_type,
            "version_sha256": sha256_text(row["text"]),
            "locator": {"kind": "page", "page": page} if page is not None else {"kind": "block", "block": number},
            "span": {"start": start, "end": end},
        }
        return {"evidence": evidence, "text": row["text"][start:end]}
