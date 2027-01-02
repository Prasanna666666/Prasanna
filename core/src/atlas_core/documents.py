"""The Core-owned document source (WP3.2): a bounded, deterministic path from a designated folder to exact evidence, with no model in it.

    designated folder --Scanner--> Extractor (bounded, stdlib only) --DocumentIndex (encrypted SQLite)--> Retriever / SourceStore --> the existing gate

* Nothing here decides who may read anything: every passage still goes through `GatedRetrieval` / `ContextBuilder` / `GatedModel`, which check the grant and the TRUSTED label
  this store reports (`StoredSource.sensitivity`). This module only produces and keeps the material, and refuses to hand out anything it cannot prove is still current.
* A file that cannot be read in full gives an explicit coverage outcome; explicitly supported, intact parts can still carry exact citations.
* A source is current only while the bytes on disk still hash to what was indexed: a changed or deleted file is unresolvable, so its old passages can never be cited.
* Newest first means the file system's modification time. A date found inside a document is kept separately (`created`) and never replaces it.
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import shutil
import stat
import threading
import unicodedata
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from kit.db import connect

from . import picture_text
from .access import AccessCheck, SourceAccess
from .document_details import document_details
from .document_formats import EXTRACTORS, LARGE_SUFFIXES, Extracted, ExtractionError, max_bytes, paragraph_blocks
from .document_worker import BINARY_FORMATS, OCR_MAX_PAGES_PER_DOCUMENT, ExtractionDeferred, extract_binary
from .evidence import StoredSource, sha256_text
from .evidence import dated as _dated
from .grouping import document_topics
from .policy import PermissionRevoked
from .rules import Rules, load_rules

MAX_FILES = 20_000  # a folder with more files is scanned only that far and says so: coverage is never complete
MIN_SCAN_FILES = 100
MAX_DIRECTORY_ENTRIES = 50_000  # bound temporary filename sorting before classifying a directory
MIN_FREE_BYTES = 64 * 1024 * 1024  # below this much free disk, indexing pauses (and says so) instead of failing halfway
MAX_REVEAL_PATH = 4096
RESULT_LIMIT = 100  # a question may need many records; RELEVANT keeps out the ones that are not about it
READING = 20_000  # characters one search gives the model: the more items answer, the shorter the stretch of each
FETCH_CHUNK = 500  # keys per query (well under SQLite's limit on bound parameters)
RELEVANT = 0.5  # an item that holds less than this share of the best item's weight is not about the question
SPECIFIC = 0.6  # a word at least this telling, next to the most telling one, must have an item of its own
OVERLAP = 0.3  # what a word already covered still counts when the next item is chosen
NEARLY = 0.6  # another passage of the same item is added when it matches at least this well
WINDOW, SHORTEST, WINDOWS = (
    1600,
    320,
    2,
)  # characters around the best passage that go with it (at most, at least), and how many such stretches one item may give
SAME_TIME = 1e-6  # seconds: a stored time is a float of the file system's nanoseconds
MIN_FUZZY = 5  # a shorter word is searched as it is written
_RECORDS = frozenset({".csv", ".tsv"})  # every block is a record of its own
HASH_CACHE_LIMIT = 4096  # content hashes kept per process (path and opaque file-version identity -> SHA-256); cleared when full
MIN_WORD = 2  # words shorter than this are neither indexed nor searched (except one character of an unspaced script: see _indexable)
SCHEMA_VERSION = 6  # 2: postings; 3: unspaced-script bigrams; 4: PDF page starts; 5: NFKC matching and folder-arrival journal/snapshot; 6: durable file-version identity in document and watcher rows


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


@dataclass(frozen=True)
class Found:
    """A document found in the watched folder: its relative path and size."""

    rel_path: str
    size: int
    mtime: float | None  # None: the file system gave no usable time (counted in coverage; ordered after every file that has one)
    kind: str  # "file" or a refusal code (symlink_refused)
    version: str | None = None  # opaque stat identity: device, inode, size, mtime_ns and ctime_ns


def race_safe_platform() -> bool:
    """Descriptor-relative, no-follow traversal is the only way to keep a file outside the root unreachable while the tree changes under us; without it the scanner refuses to run."""
    return hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd and os.scandir in os.supports_fd


_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
_FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


class BackgroundYield(RuntimeError):
    """Stop a partial background listing without admitting it as a new snapshot."""


def _check_yield(yield_to: Callable[[], bool] | None) -> None:
    if yield_to is not None and yield_to():
        raise BackgroundYield


def _housekeeping(name: str) -> bool:
    """What the system or an office program keeps beside the owner's files (.DS_Store, ._ copies, ~$ lock files, Atlas's own manifest): not a
    document, so not listed or counted. A `.name.icloud` entry is kept: it stands for a document that is not downloaded."""
    return name.startswith("~$") or (name.startswith(".") and not name.endswith(".icloud"))


class DirectoryListingBound(RuntimeError):
    """Stop before sorting an unbounded directory; the listing is never reported complete."""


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

    @property
    def file_limit(self) -> int:
        """Return the maximum number of files the document index will scan."""
        return self._max_files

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
            return Found(rel, st.st_size, self.stat_time(st), "file", _file_version(st))
        return Found(rel, 0, None, "unsupported_entry")  # a device, socket or pipe: reported, never opened

    def _listing(self, parts: tuple[str, ...], *, yield_to: Callable[[], bool] | None = None) -> list[tuple[str, Found | None]]:
        """Each entry of one directory as (name, Found or None for a sub-directory). Entries are classified while the directory descriptor is still open; an entry that cannot be
        examined becomes a failed item instead of being lost."""
        fd = self._open_dir(parts)
        out: list[tuple[str, Found | None]] = []
        try:
            self._guard()
            with os.scandir(fd) as entries:
                candidates: list[os.DirEntry[str]] = []
                for entry in entries:
                    _check_yield(yield_to)
                    if len(candidates) >= MAX_DIRECTORY_ENTRIES:
                        raise DirectoryListingBound
                    candidates.append(entry)
                for entry in sorted(candidates, key=lambda e: e.name):
                    _check_yield(yield_to)
                    self._guard()
                    if _housekeeping(entry.name):
                        continue
                    rel = "/".join((*parts, entry.name))
                    try:
                        out.append((entry.name, self._classify(entry, rel)))
                    except OSError:
                        out.append((entry.name, Found(rel, 0, None, "unreadable_entry")))
        finally:
            os.close(fd)
        return out

    def walk(self, *, yield_to: Callable[[], bool] | None = None) -> tuple[list[Found], bool]:
        """Every item below the root (breadth first, sorted, so the result is deterministic) and whether the walk was cut off by the file limit. A directory or an entry that
        cannot be read is NOT dropped: it becomes a failed item (`unreadable_directory` / `unreadable_entry`), so the scan can never look complete when part of the tree was not inspected."""
        found: list[Found] = []
        queue: deque[tuple[str, ...]] = deque([()])
        while queue:
            _check_yield(yield_to)
            parts = queue.popleft()
            try:
                entries = self._listing(parts, yield_to=yield_to) if yield_to is not None else self._listing(parts)
            except DirectoryListingBound:
                return found, True
            except OSError:
                if len(found) >= self._max_files:
                    return found, True
                found.append(Found("/".join(parts) or ".", 0, None, "unreadable_directory"))
                continue
            for name, item in entries:
                _check_yield(yield_to)
                if len(found) >= self._max_files:
                    return found, True
                if item is None:
                    queue.append((*parts, name))
                else:
                    found.append(item)
        return found, False

    def stat_file(self, rel_path: str) -> os.stat_result:
        """The no-follow stat of one regular file below the root, opened through the same confined parent descriptor as `read` (no bytes read), or ExtractionError."""
        pure = PurePosixPath(rel_path)
        parts = pure.parts
        if not parts or pure.is_absolute() or ".." in parts or "\x00" in rel_path:
            raise ExtractionError("unreadable")
        try:
            parent = self._open_dir(parts[:-1])
            try:
                self._guard()
                info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            finally:
                os.close(parent)
        except OSError:
            raise ExtractionError("unreadable") from None
        if not stat.S_ISREG(info.st_mode):
            raise ExtractionError("unreadable")
        return info

    def read(self, rel_path: str) -> bytes:
        """The bytes of one regular file, or ExtractionError. No absolute path, no '..', no link on ANY component (checked by the open itself, not beforehand), and at most max_bytes(suffix)
        (a bigger file is oversized, not truncated)."""
        pure = PurePosixPath(rel_path)
        parts = pure.parts
        if not parts or pure.is_absolute() or ".." in parts or "\x00" in rel_path:
            raise ExtractionError("unreadable")
        limit = max_bytes(pure.suffix.lower())
        try:
            parent = self._open_dir(parts[:-1])
            try:
                self._guard()
                fd = os.open(parts[-1], _FILE_FLAGS, dir_fd=parent)
                with os.fdopen(fd, "rb") as handle:
                    before = os.fstat(handle.fileno())
                    if not stat.S_ISREG(before.st_mode):
                        raise ExtractionError("unreadable")
                    if before.st_size > limit:
                        raise ExtractionError("oversized")
                    data = handle.read(limit + 1)
                    self._guard()
                    current = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                    if _source_identity(before) != _source_identity(os.fstat(handle.fileno())) or _source_identity(before) != _source_identity(current):
                        raise ExtractionError("unreadable")
            finally:
                os.close(parent)
        except OSError:
            raise ExtractionError("unreadable") from None
        if len(data) > limit:
            raise ExtractionError("oversized")
        return data


def _source_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _file_version(info: os.stat_result) -> str:
    """A stable opaque version identity that detects same-size replacements even when mtime is restored."""
    return hashlib.sha256("|".join(str(value) for value in _source_identity(info)).encode("ascii")).hexdigest()


def source_id_for(rel_path: str) -> str:
    """An opaque identifier that carries none of the file's name or content (the contract's Opaque pattern)."""
    return "d" + hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:24]


def iso_utc(epoch: float | None) -> str | None:
    """A stored modification time or message date as an ISO-8601 UTC timestamp; None when there is none (never guessed)."""
    if epoch is None:
        return None
    return datetime.fromtimestamp(float(epoch), tz=UTC).isoformat().replace("+00:00", "Z")


def terms(query: str) -> list[str]:
    """Return the sorted search terms found in a query."""
    return sorted(set(_query_words(query)))


_FILLER = frozenset(  # words that make a sentence but say nothing about its subject
    [
        "a",
        "about",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "can",
        "come",
        "coming",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "get",
        "give",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "know",
        "let",
        "like",
        "many",
        "me",
        "much",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "say",
        "show",
        "tell",
        "that",
        "the",
        "their",
        "them",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "up",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)
_SHORTEST_PLURAL = 4


def question_terms(query: str) -> list[str]:
    """The words of a question worth searching for: without the filler words (unless there is nothing else), and each in its singular and plural
    form, so "which trips do I have" finds what is stored as "Trip" and not everything that contains "have"."""
    words = terms(query)
    said = [word for word in words if word not in _FILLER]
    if not said:
        return words
    forms = {form for word in said if word.isascii() and word.isalpha() and len(word) >= _SHORTEST_PLURAL - 1 for form in _forms(word)}
    return sorted({*said, *forms})


def matched(words: Sequence[str], text: str) -> int:
    """How many of these words stand in the text."""
    return len(set(words).intersection(_tokens(text)))


def _forms(word: str) -> tuple[str, ...]:
    if len(word) >= _SHORTEST_PLURAL and word.endswith("ies"):
        return (f"{word[:-3]}y",)
    if len(word) >= _SHORTEST_PLURAL and word.endswith("s") and not word.endswith("ss"):
        return (word[:-1],)
    return (f"{word}s",)


def _spread(
    items: Sequence[tuple[str, frozenset[str]]], weights: Mapping[str, float], limit: int, *, covered: frozenset[str] = frozenset()
) -> list[tuple[str, frozenset[str]]]:
    """At most `limit` of the items, which come best first: each next one is the item that adds most words no chosen item has yet, then the best of the rest that are about the question."""
    if not items:
        return []
    best = sum(weights[word] for word in items[0][1])
    heavy = SPECIFIC * max(weights[word] for _, held in items for word in held)
    chosen: list[tuple[str, frozenset[str]]] = []
    combinations = list(dict.fromkeys(held for _, held in items))
    while len(chosen) < limit:
        new = {held: held - covered for held in combinations}
        held = max(combinations, key=lambda one: sum(weights[word] for word in new[one]) + OVERLAP * sum(weights[word] for word in one))
        if not new[held] or max(weights[word] for word in new[held]) < heavy:
            break
        chosen.append(next(item for item in items if item[1] == held))
        covered |= held
    taken = {key for key, _ in chosen}
    rest = (item for item in items if item[0] not in taken and sum(weights[word] for word in item[1]) >= RELEVANT * best)
    return [*chosen, *itertools.islice(rest, limit - len(chosen))]


def _one_slip(word: str, other: str) -> bool:
    """One letter wrong, missing, extra, or two neighbours swapped."""
    short, long = sorted((word, other), key=len)
    if len(long) - len(short) > 1:
        return False
    at = next((n for n, (a, b) in enumerate(zip(short, long, strict=False)) if a != b), len(short))
    if len(short) < len(long):
        return short[at:] == long[at + 1 :]
    swapped = short[at + 1 : at + 2] == long[at : at + 1] and short[at : at + 1] == long[at + 1 : at + 2] and short[at + 2 :] == long[at + 2 :]
    return swapped or short[at + 1 :] == long[at + 1 :]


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
    version: str | None = None


Snapshot = dict[
    str, tuple[int, float | None, str] | tuple[int, float | None, str, str | None]
]  # legacy snapshots may omit the version until their next successful look


class ChangeFeed(Protocol):
    """Where the watcher learns what changed since it last looked: (changes, the feed's own new cursor, whether the listing was cut off). The portable feed
    lists the folder and compares it with the stored snapshot; a platform event stream (with its own event id as the cursor) can stand behind
    the same interface. Every feed reads names, sizes and times only, through the guarded scanner."""

    def changes(self, known: Snapshot, cursor: str | None) -> tuple[list[Change], str | None, bool]:
        """Return the document changes since a known snapshot, starting from a cursor."""
        ...


def _unobserved(name: str, blocked: set[str], limited: bool) -> bool:
    return limited or "." in blocked or any(str(parent) in blocked for parent in PurePosixPath(name).parents)


def diff_snapshot(known: Snapshot, found: Sequence[Found], cut_off: bool, *, yield_to: Callable[[], bool] | None = None) -> list[Change]:
    """The changes that turn `known` into what was found: additions and changes in listing order, then removals in name order. Nothing is taken as removed
    when the listing was cut off, nor below a directory that could not be read (absence there is not evidence of removal)."""
    out: list[Change] = []
    seen: set[str] = set()
    for item in found:
        _check_yield(yield_to)
        seen.add(item.rel_path)
        before, now = known.get(item.rel_path), (item.size, item.mtime, item.kind, item.version)
        if before is not None and len(before) == 3:  # noqa: PLR2004 — legacy three-field snapshots are upgraded once
            before = (*before, None)
        if before is None or tuple(before) != now:
            out.append(Change(item.rel_path, "added" if before is None else "changed", item.size, item.mtime, item.kind, item.version))
    blocked = {item.rel_path for item in found if item.kind == "unreadable_directory"}
    for rel in sorted(set(known) - seen):
        _check_yield(yield_to)
        previous = known[rel]
        size, mtime, kind = previous[:3]
        version = previous[3] if len(previous) == 4 else None  # noqa: PLR2004 — four fields include the version identity
        if _unobserved(rel, blocked, cut_off):
            if kind != "unobserved":
                out.append(Change(rel, "withheld", size, mtime, "unobserved", version))
        else:
            out.append(Change(rel, "removed", 0, None, kind, version))
    return out


class SnapshotFeed:
    """The portable feed: one guarded listing of the folder, compared with the snapshot. It keeps no cursor of its own (the snapshot is the cursor)."""

    def __init__(self, scanner: Scanner, yield_to: Callable[[], bool] | None = None) -> None:
        self._scanner, self._yield_to = scanner, yield_to

    def changes(self, known: Snapshot, cursor: str | None) -> tuple[list[Change], str | None, bool]:
        """Return the document changes since a known snapshot, scanning the folder and diffing against it."""
        found, cut_off = self._scanner.walk(yield_to=self._yield_to) if self._yield_to is not None else self._scanner.walk()
        changes = diff_snapshot(known, found, cut_off, yield_to=self._yield_to)
        # A snapshot has at most one change per path, unlike an event feed. Remove vanished
        # material first, then make the most recent additions and edits usable in the first slice.
        changes.sort(key=lambda c: (c.change not in {"removed", "withheld"}, c.mtime is None, -(c.mtime or 0), c.rel_path))
        return changes, None, cut_off


OCRWorker = Callable[[bytes, int, Callable[[], bool] | None], list[dict[str, Any]]]
OCR_SEARCH_MAX_TERMS = 12
OCR_SEARCH_MAX_RESULTS = 12
DOCUMENT_LIST_LIMIT = 200  # NA-93: the Documents screen lists names, newest first, without a query
GROUPED_LIMIT, GROUPED_CHARS = 5000, 6000  # documents classified for the Documents page, and the text read of each
_OCR_POSTINGS_PAGE_LIMIT = 250
_OCR_EXCERPT_LIMIT = 360
OCR_BETTER_COPY_BELOW = 0.7  # UC-L05: the qualified recognition threshold (document_worker qualification); below it a clearer copy is asked for
_OCR_POSTINGS_DDL = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS ocr_postings (
  term TEXT NOT NULL, source_id TEXT NOT NULL, page INTEGER NOT NULL,
  PRIMARY KEY (term, source_id, page)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ocr_postings_by_file ON ocr_postings(source_id);
CREATE TABLE IF NOT EXISTS ocr_reviewed (
  source_id TEXT NOT NULL, page INTEGER NOT NULL, scan_version TEXT NOT NULL, draft_digest TEXT NOT NULL,
  evidence_id TEXT NOT NULL UNIQUE,
  PRIMARY KEY (source_id, page)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ocr_review_clock (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL
);
INSERT OR IGNORE INTO ocr_review_clock VALUES(1,0);
CREATE TRIGGER IF NOT EXISTS ocr_review_stamp_insert AFTER INSERT ON ocr_reviewed
BEGIN
  UPDATE ocr_review_clock SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS ocr_review_stamp_delete AFTER DELETE ON ocr_reviewed
BEGIN
  UPDATE ocr_review_clock SET revision=revision+1 WHERE singleton=1;
END;
DROP TRIGGER IF EXISTS docs_clear_ocr_review_update;
CREATE TRIGGER IF NOT EXISTS docs_clear_ocr_review_update AFTER UPDATE OF ocr_candidates ON docs
WHEN NEW.ocr_candidates IS NULL OR NEW.content_sha IS NOT OLD.content_sha
BEGIN
  DELETE FROM ocr_reviewed WHERE source_id=OLD.source_id;
END;
CREATE TRIGGER IF NOT EXISTS docs_clear_ocr_review_delete AFTER DELETE ON docs
BEGIN
  DELETE FROM ocr_reviewed WHERE source_id=OLD.source_id;
END;
CREATE TRIGGER IF NOT EXISTS docs_clear_ocr_update AFTER UPDATE OF ocr_candidates ON docs
BEGIN
  DELETE FROM ocr_postings WHERE source_id=OLD.source_id;
END;
CREATE TRIGGER IF NOT EXISTS docs_clear_ocr_delete AFTER DELETE ON docs
BEGIN
  DELETE FROM ocr_postings WHERE source_id=OLD.source_id;
END;
COMMIT;
"""


TRIAGE_LIMIT = 200
TRIAGE_PATH_LIMIT = 4096
FORMAT_OF = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".odt": "odt",
    ".xlsx": "xlsx",
    ".pptx": "pptx",
    ".odp": "odp",
    ".ods": "ods",
    ".txt": "text",
    ".md": "markdown",
    ".csv": "csv",
    ".tsv": "tsv",
    ".qif": "text",
    ".ofx": "text",
    ".ics": "text",
}
# an internal reason as the contract's code: a link, a device or an entry that could not be examined is 'extraction_failed' (it was not read), never a new free-text reason
TRIAGE_REASON = {
    "ocr_required": "ocr_required",
    "unread_document_parts": "unread_document_parts",
    "unsupported_format": "unsupported_format",
    "encrypted": "encrypted",
    "corrupt": "corrupt",
    "oversized": "too_large",
    "timeout": "timeout",
}


def _review_page_details(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    pages = json.loads(value)
    return {"pages_needing_review": pages[:50], "review_page_count": len(pages)}


_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
  rel_path TEXT PRIMARY KEY, source_id TEXT UNIQUE NOT NULL, status TEXT NOT NULL, reason TEXT, content_sha TEXT, size INTEGER NOT NULL, version TEXT,
  mtime REAL, created TEXT, text TEXT, blocks TEXT, seen_gen INTEGER NOT NULL DEFAULT 0, pages TEXT, review_pages TEXT, ocr_candidates TEXT);
CREATE INDEX IF NOT EXISTS docs_order ON docs (status, mtime DESC, rel_path);
CREATE INDEX IF NOT EXISTS docs_seen_gen ON docs (seen_gen);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS arrivals (seq INTEGER PRIMARY KEY AUTOINCREMENT, rel_path TEXT NOT NULL, change TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL, kind TEXT NOT NULL, version TEXT);
CREATE INDEX IF NOT EXISTS arrivals_rel_path ON arrivals(rel_path);
CREATE TABLE IF NOT EXISTS watch_snapshot (rel_path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL, kind TEXT NOT NULL, version TEXT);
"""
# A mixed PDF stays failed for full-document coverage and old readers. Only its
# verified text-layer pages are a searchable source in this reader.
_SEARCHABLE = "(status='indexed' OR (status='failed' AND reason IN ('ocr_required','unread_document_parts') AND text IS NOT NULL))"
POSTINGS_DDL = """
CREATE TABLE IF NOT EXISTS postings (term TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY (term, key)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_key ON postings (key);
"""


class IndexStore:
    """The plumbing the two local indexes (documents, mail) share: a lock, an optional test hook, a key/value `meta` table and one transaction helper. A subclass sets `_conn`
    (an encrypted connection opened with explicit transactions) and `_lock`."""

    _conn: Any
    _lock: threading.RLock
    _triage_revision: int = 0
    _coverage_cache: tuple[int, dict[str, Any]] | None = None
    _hash_cache: dict[tuple[str, str], str]
    hook: Callable[[str], None] | None = None
    _write_guard: Callable[[], None] | None = None  # the access check that must pass INSIDE every write (see _transaction)

    result_limit = RESULT_LIMIT  # PRD-Q09: a search returns at most this many passages; the retrieval reports when it hit the limit

    def _hit(self, name: str) -> None:
        if self.hook is not None:
            self.hook(name)

    def pause_growth(self, reason: str) -> None:
        """Stop taking in new items and say why (coverage shows `paused`). Nothing already indexed is touched, and the next `run` clears the pause. Used when the disk is nearly full."""
        with self._lock:
            if self._meta("paused") != reason:
                self._transaction(lambda: self._set_meta("paused", reason))

    def rebuild_state(self) -> str:
        """Return the current document index rebuild state under the lock."""
        with self._lock:
            return self._meta("cache_rebuild", "idle")

    def request_cache_rebuild(self) -> str:
        """Request a rebuild of the document cache and return the rebuild state."""
        with self._lock:
            state = self.rebuild_state()
            if state not in ("queued", "rebuilding"):
                self._transaction(lambda: self._set_meta("cache_rebuild", "queued"))
                state = "queued"
            return state

    def begin_cache_rebuild(self) -> None:
        """Mark the start of a document cache rebuild under the lock."""
        with self._lock:
            if self.rebuild_state() != "queued":
                return

            def reset() -> None:
                self._discard_cached_text()
                self._conn.execute("DELETE FROM postings")
                self._set_meta("cache_rebuild", "rebuilding")

            self._transaction(reset)

    def finish_cache_rebuild(self, pending: int) -> None:
        """Mark the end of a document cache rebuild with the number of pending changes."""
        with self._lock:
            if pending == 0 and self.rebuild_state() == "rebuilding":
                self._transaction(lambda: self._set_meta("cache_rebuild", "finished"))

    def _discard_cached_text(self) -> None:
        raise NotImplementedError  # a subclass resets only its derived cache rows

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

    def _weights(self, words: Sequence[str]) -> dict[str, float]:
        """How much each word of the question says about where the answer is: a word that stands in few of the owner's items (a name, a number) says far more than one
        that stands in many. A word that stands nowhere is replaced by the nearest one that does, so a slip of the finger still finds its item."""
        marks = ",".join("?" for _ in words)
        with self._lock:
            held = {
                r["term"]: r["n"]
                for r in self._conn.execute(
                    f"SELECT term, count(*) AS n FROM postings WHERE term IN ({marks}) GROUP BY term",  # nosec B608 - fixed SQL identifiers; values are bound parameters
                    list(words),
                )
            }
            total = self._conn.execute("SELECT count(DISTINCT key) FROM postings").fetchone()[0]
            for word in words:
                if word not in held and not any(form in held for form in _forms(word)) and (near := self._nearest(word)) is not None:
                    held[near[0]] = near[1]
        return {word: math.log(1 + (total - n + 0.5) / (n + 0.5)) for word, n in held.items()}

    def _nearest(self, word: str) -> tuple[str, int] | None:
        """The indexed word that is one slip away from a longer word: one letter wrong, missing, extra or swapped with its neighbour. Its first letter must be right."""
        if len(word) < MIN_FUZZY or not word.isascii() or not word.isalpha():
            return None
        rows = self._conn.execute(
            "SELECT term, count(*) AS n FROM postings WHERE term>=? AND term<? AND length(term) BETWEEN ? AND ? GROUP BY term ORDER BY n DESC, term",
            (word[0], chr(ord(word[0]) + 1), len(word) - 1, len(word) + 1),
        )
        return next(((str(row["term"]), int(row["n"])) for row in rows if _one_slip(word, str(row["term"]))), None)

    def _scored(self, weights: Mapping[str, float], trusted_join: str, trusted_date: str) -> list[tuple[str, frozenset[str]]]:
        """(key, the question's words it holds) of every searchable item that holds any, best first and newest first among equals. Internal SQL fragments only."""
        if not weights:
            return []
        words = list(weights)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT p.key, group_concat(p.term,' ') AS held, COALESCE({trusted_date},0.0) AS stamp "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                f"FROM postings p {trusted_join} WHERE p.term IN ({','.join('?' for _ in words)}) GROUP BY p.key",
                words,
            ).fetchall()
        worth: dict[str, tuple[float, frozenset[str]]] = {}  # the same few combinations of words come back for thousands of items
        for row in rows:
            if row["held"] not in worth:
                held = frozenset(row["held"].split(" "))
                worth[row["held"]] = (sum(weights[word] for word in held), held)
        ranked = sorted(rows, key=lambda row: (-worth[row["held"]][0], -row["stamp"], row["key"]))
        return [(row["key"], worth[row["held"]][1]) for row in ranked]

    def _rank(
        self,
        weights: Mapping[str, float],
        scored: Sequence[tuple[str, frozenset[str]]],
        fetch: Callable[[list[str]], list[Any]],
        passages_of: Callable[[Any], Iterable[dict[str, Any]]],
        order: Callable[[Any], tuple[Any, ...]],
        verify: Callable[[Any], bool],
        around: Callable[[Any, list[dict[str, Any]], list[float], int], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """The best items as a whole first, then the part of each that answers. The words an item holds decide, and after each choice the words still without an item count
        most, so a question about two things gets an item for each. An item that adds little to the best one is left out: the model reads what matters. Between items
        that hold the same words, the one where they stand together in one passage goes first."""
        found: list[tuple[frozenset[str], tuple[Any, ...], tuple[Any, list[dict[str, Any]], list[float]]]] = []
        left = list(scored)
        while left and len(found) < RESULT_LIMIT:
            batch = _spread(left, weights, RESULT_LIMIT, covered=frozenset().union(*(held for held, _, _ in found)))
            if not batch:
                break
            held_by = dict(batch)
            left = [row for row in left if row[0] not in held_by]
            for row in fetch(list(held_by)):
                passages = list(passages_of(row))
                scores = [sum(weights.get(word, 0.0) for word in set(_tokens(passage["text"]))) for passage in passages]
                if passages and max(scores) > 0 and verify(row):
                    held = held_by[self._key_of(row)]
                    found.append((held, (-round(max(scores), 6), *order(row)), (row, passages, scores)))
        found.sort(key=lambda hit: (-round(sum(weights[word] for word in hit[0]), 6), hit[1]))
        chosen = _spread([(str(n), held) for n, (held, _, _) in enumerate(found)], weights, RESULT_LIMIT)
        window = max(SHORTEST, min(WINDOW, READING // max(1, len(chosen))))
        return [passage for n, _ in chosen for passage in around(*found[int(n)][2], window)][:RESULT_LIMIT]

    @staticmethod
    def _key_of(row: Any) -> str:
        return str(row["rel_path"])

    def _transaction(self, body: Callable[[], object], *, guarded: bool = True) -> None:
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
                self._triage_revision += 1
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def unreadable(self, limit: int = TRIAGE_LIMIT, *, offset: int = 0) -> tuple[list[dict[str, Any]], bool]:
        """Return the unreadable documents up to a limit, starting from an offset."""
        raise NotImplementedError

    def _unreadable_count(self) -> int:
        raise NotImplementedError

    def unreadable_page(self, limit: int, offset: int) -> tuple[list[dict[str, Any]], int, tuple[int, int]]:
        """Return one page of unreadable documents with the total count and the page range."""
        with self._lock:
            rows, _ = self.unreadable(limit, offset=offset)
            total = self._unreadable_count()
            database_revision = int(self._conn.execute("PRAGMA data_version").fetchone()[0])
            return rows, total, (self._triage_revision, database_revision)


def _extraction_flags(extracted: Extracted) -> tuple[str, str | None, tuple[int, ...]]:
    """The status, reason and review pages of a successful extraction: pages needing OCR or unread parts make it failed."""
    if extracted.review_pages:
        return "failed", "ocr_required", extracted.review_pages
    if extracted.unread_document_parts:
        return "failed", "unread_document_parts", ()
    return "indexed", None, ()


def _document_details_json(rel_path: str, raw: bytes | None, status: str, data: str | None, extracted: Extracted | None) -> str | None:
    """The stored JSON details of an indexed or failed document with a readable original, or None when there are none to store."""
    if raw is None or status not in ("indexed", "failed") or data is None:
        return None
    text = extracted.text if extracted is not None else ""
    pages = extracted.pages if extracted is not None else ()
    blocks = len(extracted.blocks) if extracted is not None else 0
    return json.dumps(document_details(PurePosixPath(rel_path).suffix.lower(), raw, text, pages, blocks), sort_keys=True)


class DocumentIndex(IndexStore):
    """The encrypted, restart-safe index of one designated folder. Every document's state change (and its text) commits as ONE transaction, so a crash leaves each document
    either as it was or fully in its new state; re-running any step is harmless (same bytes -> same result)."""

    def __init__(  # noqa: PLR0913 - explicit independent source, storage, policy and optional OCR provider
        self,
        path: Path,
        key: str | None,
        root: Path,
        source_type: str,
        rules: Rules | None = None,
        sensitivity: str | None = None,
        *,
        access: AccessCheck,
        automatic_ocr: OCRWorker | None = None,
        folder_file: Path | None = None,  # the saved folder setting (one absolute path, first line); read before each search so a change needs no restart
    ) -> None:
        rules = rules or load_rules()
        label = sensitivity or rules.sensitivity_of(source_type)
        if label not in rules.raw["sensitivity_order"]:
            raise ValueError("unknown sensitivity")
        self.source_type, self.label, self._access, self._automatic_ocr = source_type, label, access, automatic_ocr
        self._folder_file = folder_file
        self._hash_cache = {}  # (path, opaque file-version identity) -> content SHA-256, for this process only
        self.scanner = Scanner(root, guard=self._require)
        self._write_guard = self._require
        self.hook: Callable[[str], None] | None = None  # tests: called at each boundary; an exception inside a transaction rolls it back (a simulated crash)
        self.free_bytes: Callable[[], int] = lambda: shutil.disk_usage(path.parent).free
        self.cancelled = threading.Event()
        self.feed: ChangeFeed | None = None  # UC-039: where arrivals are learned; None is the portable snapshot feed over this index's scanner
        self._watch_lock = threading.Lock()  # one detection or application at a time; the index lock is NOT held while the folder is listed
        self._withdrawn: set[str] = set()  # paths found changed on disk, to be read again by the search that found them
        self._lock = threading.RLock()
        self._conn = connect(path, key)
        try:  # ATLAS-CORE-084: a constructor that fails after acquiring its connection closes it here, at the acquisition site
            self._initialize_storage()
        except BaseException:
            self._conn.close()
            raise

    def _initialize_storage(self) -> None:
        self._conn.isolation_level = None
        self._conn.execute("PRAGMA secure_delete = ON")  # a purged text's pages are overwritten in the file, not merely unlinked (as memory.py and tasks.py)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._ensure_readable_schema()
            self._ensure_version_columns()
            if "details" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(docs)")}:
                self._conn.execute("ALTER TABLE docs ADD COLUMN details TEXT")  # every detail the file holds (document_details.py); one atomic statement
            if "pages" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(docs)")}:
                self._conn.execute(
                    "ALTER TABLE docs ADD COLUMN pages TEXT"
                )  # schema 3 -> 4: one atomic statement; a file it had judged unsupported is re-judged at the next scan
        with self._lock:
            if "review_pages" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(docs)")}:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    self._conn.execute("ALTER TABLE docs ADD COLUMN review_pages TEXT")
                    if self._conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='postings'").fetchone():
                        self._conn.execute("DELETE FROM postings WHERE key IN (SELECT rel_path FROM docs WHERE lower(substr(rel_path,-4))='.pdf')")
                    self._conn.execute(
                        "UPDATE docs SET status='pending', reason=NULL, content_sha=NULL, text=NULL, blocks=NULL, details=NULL, pages=NULL WHERE status='indexed' AND lower(substr(rel_path,-4))='.pdf'"
                    )
                    self._conn.execute("COMMIT")
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        self._prepare_postings(lambda: ((r["rel_path"], r["text"]) for r in self._conn.execute(f"SELECT rel_path, text FROM docs WHERE {_SEARCHABLE}")))  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        with self._lock:
            budget = self._meta("owner_scan_budget")
            if budget.isascii() and budget.isdigit() and len(budget) <= len(str(MAX_FILES)):
                self.scanner._max_files = min(MAX_FILES, max(MIN_SCAN_FILES, int(budget)))
            self._migrate_format_coverage("word_coverage_v2", ".docx")
            self._migrate_format_coverage("word_hidden_parts_v1", ".docx")
            if ".pdf" in EXTRACTORS:
                self._migrate_format_coverage("pdf_raster_coverage_v1", ".pdf")
                self._migrate_format_coverage("pdf_unread_parts_v1", ".pdf")
                self._prepare_ocr_index()
            for suffix in sorted(LARGE_SUFFIXES & EXTRACTORS.keys()):
                self._migrate_refused(suffix)
            for suffix in (".odt", ".xlsx", ".pptx", ".odp", ".ods"):
                if suffix in EXTRACTORS:
                    self._migrate_format_coverage(f"readable_format_{suffix[1:]}_v1", suffix, previously_unsupported=True)

    def _ensure_version_columns(self) -> None:
        """Add durable file-version identity to pre-existing indexes; NULL legacy rows are re-detected on the next scan."""
        for table in ("docs", "arrivals", "watch_snapshot"):
            columns = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            if "version" not in columns:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN version TEXT")

    def _ensure_readable_schema(self) -> None:
        if self._conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
            raise ValueError("newer index than this code understands")
        if "ocr_candidates" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(docs)")}:
            self._conn.execute("ALTER TABLE docs ADD COLUMN ocr_candidates TEXT")
        self._conn.executescript(_OCR_POSTINGS_DDL)

    def _prepare_ocr_index(self) -> None:
        self._migrate_format_coverage("pdf_scan_fingerprint_v1", ".pdf")
        if self._automatic_ocr is not None:
            self._migrate_format_coverage("pdf_automatic_ocr_v1", ".pdf")
            return
        # Turning off preparation purges unreviewed transcripts; ordinary indexed text is untouched.
        self._conn.execute("UPDATE docs SET ocr_candidates=NULL WHERE ocr_candidates IS NOT NULL")
        self._conn.execute("DELETE FROM meta WHERE key='pdf_automatic_ocr_v1'")

    def _migrate_format_coverage(self, revision_key: str, suffix: str, *, previously_unsupported: bool = False) -> None:
        """Invalidate the affected derived rows for this format, without reading originals."""
        if self._meta(revision_key) == "1":
            return
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            if previously_unsupported:
                affected = "status='unsupported' AND reason='unsupported_format'"
            else:
                affected = "(status='indexed' OR (status='failed' AND reason='ocr_required'))" if suffix == ".pdf" else "status='indexed'"
            old = f"{affected} AND lower(substr(rel_path,-?))=?"
            params = (len(suffix), suffix)
            self._conn.execute(f"DELETE FROM postings WHERE key IN (SELECT rel_path FROM docs WHERE {old})", params)  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
            self._conn.execute(
                f"UPDATE docs SET status='pending', reason=NULL, content_sha=NULL, text=NULL, blocks=NULL, details=NULL, pages=NULL, review_pages=NULL, ocr_candidates=NULL WHERE {old}",  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                params,
            )
            self._set_meta(revision_key, "1")
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    def _migrate_refused(self, suffix: str) -> None:
        """Once per format: queue again what the smaller size limit ('oversized') or the refusal of owner-password PDFs ('encrypted') left unread."""
        revision_key = f"large_and_owner_locked_v1_{suffix[1:]}"
        if self._meta(revision_key) == "1":
            return
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "UPDATE docs SET status='pending', reason=NULL, content_sha=NULL WHERE status='failed' AND reason IN ('oversized','encrypted') AND lower(substr(rel_path,-?))=?",
                (len(suffix), suffix),
            )
            self._set_meta(revision_key, "1")
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        """Close the document index database connection."""
        self._conn.close()

    # -- plumbing ----------------------------------------------------------------------------------------------------------------------------

    # -- scanning: what is in the folder now (cheap: names and times only) ------------------------------------------------------------------------
    def _require(self) -> None:
        """Nothing is scanned, indexed, searched or read unless the owner's grant AND the platform permission are current right now (checked again at every use)."""
        if not self._access.permitted(self.source_type):
            raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])

    def scan_budget(self) -> dict[str, Any]:
        """Return the current document scan budget."""
        self._require()
        with self._lock:
            return {
                "source_type": self.source_type,
                "limit": self.scanner.file_limit,
                "minimum": MIN_SCAN_FILES,
                "maximum": MAX_FILES,
                "directory_maximum": MAX_DIRECTORY_ENTRIES,
                "refresh_pending": self._meta("scan_state") != "done",
            }

    def change_scan_budget(self, amount: int, commit_if_current: Callable[[Callable[[], None]], bool]) -> dict[str, Any]:
        """Change the document scan budget to a new amount when it is within the allowed range."""
        if not MIN_SCAN_FILES <= amount <= MAX_FILES:
            raise ValueError("scan_budget_invalid")
        with self._watch_lock, self._lock:
            if amount != self.scanner.file_limit:

                def store() -> None:
                    self._set_meta("owner_scan_budget", str(amount))
                    self._set_meta("scan_state", "running")

                def guarded() -> None:
                    if not commit_if_current(store):
                        raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])

                self._transaction(guarded)
                self.scanner._max_files = amount
            return self.scan_budget()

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
        self._reconcile_unseen(found, cut_off, gen)
        self._set_meta("generation", str(gen))
        self._set_meta("scan_cut_off", "1" if cut_off else "0")
        self._set_meta("scan_state", "done")

    def _reconcile_unseen(self, found: Sequence[Found], cut_off: bool, gen: int) -> None:
        """Unseen after a limited or blocked walk is not evidence that a source was removed."""
        self._conn.execute("DELETE FROM postings WHERE key IN (SELECT rel_path FROM docs WHERE seen_gen < ?)", (gen,))
        blocked = {item.rel_path for item in found if item.kind == "unreadable_directory"}
        unseen = (r["rel_path"] for r in self._conn.execute("SELECT rel_path FROM docs WHERE seen_gen < ?", (gen,)).fetchall())
        withheld, gone = [], []
        for name in unseen:
            if _unobserved(name, blocked, cut_off):
                withheld.append((name,))
            else:
                gone.append((name,))
        self._conn.executemany("DELETE FROM docs WHERE rel_path=?", gone)
        self._withhold_paths(withheld)

    def _withhold_paths(self, paths: Sequence[tuple[str]]) -> None:
        self._conn.executemany("DELETE FROM postings WHERE key=?", paths)
        self._conn.executemany(
            "UPDATE docs SET status='unobserved', reason=NULL, content_sha=NULL, text=NULL, blocks=NULL, details=NULL, pages=NULL, created=NULL, review_pages=NULL, ocr_candidates=NULL WHERE rel_path=?",
            paths,
        )

    def _note_file(self, item: Found, gen: int) -> None:
        row = self._conn.execute("SELECT status, reason, content_sha, size, mtime, version FROM docs WHERE rel_path=?", (item.rel_path,)).fetchone()
        status, reason = ("pending", None)
        if item.kind != "file":
            status, reason = "failed", item.kind
        elif EXTRACTORS.get(PurePosixPath(item.rel_path).suffix.lower()) is None:
            status, reason = "unsupported", "unsupported_format"
        if row is not None and (row["size"], row["mtime"], row["version"]) == (item.size, item.mtime, item.version):
            retained = row["status"] in ("indexed", status)
            retained = retained or (status == "pending" and row["reason"] in ("ocr_required", "unread_document_parts") and row["content_sha"] is not None)
        else:
            retained = False
        if retained:
            self._conn.execute("UPDATE docs SET seen_gen=? WHERE rel_path=?", (gen, item.rel_path))
            return  # unchanged since it was last indexed (or last judged): nothing to redo
        self._conn.execute("DELETE FROM postings WHERE key=?", (item.rel_path,))  # a changed file is answered from nothing until it is indexed again
        self._conn.execute(
            "INSERT OR REPLACE INTO docs (rel_path, source_id, status, reason, size, mtime, version, seen_gen) VALUES (?,?,?,?,?,?,?,?)",
            (item.rel_path, source_id_for(item.rel_path), status, reason, item.size, item.mtime, item.version, gen),
        )

    # -- the folder-arrival watcher (UC-039): a durable journal of what changed, applied a bounded batch at a time ---------------------------------------
    def watch_arrivals(self, max_events: int = ARRIVAL_BATCH) -> dict[str, int]:
        """One watcher step: learn what changed since the last look, then apply at most `max_events` journal entries. The new and changed files become
        pending (indexed by `run`, newest first, a slice at a time); a removed file is forgotten with its text. Returns counts only."""
        return {"detected": self.detect_arrivals(), "applied": self.apply_arrivals(max_events)}

    def _untracked_local_files(self) -> Snapshot:
        """A previous full scan may have known files before the default watcher ran."""
        rows = self._conn.execute(
            "SELECT d.rel_path, d.size, d.mtime, d.version, CASE WHEN d.status='unobserved' THEN d.status "
            "WHEN d.reason IN ('symlink_refused','unreadable_entry','unreadable_directory','unsupported_entry') "
            "THEN d.reason ELSE 'file' END AS kind FROM docs d "
            "WHERE NOT EXISTS (SELECT 1 FROM watch_snapshot w WHERE w.rel_path=d.rel_path) "
            "AND NOT EXISTS (SELECT 1 FROM arrivals a WHERE a.rel_path=d.rel_path)"
        )
        return {r["rel_path"]: (int(r["size"]), r["mtime"], r["kind"], r["version"]) for r in rows}

    def detect_arrivals(self, *, yield_to: Callable[[], bool] | None = None, only: str | None = None) -> int:
        """Ask the feed what changed against the stored snapshot and record each change as ONE journal entry, in the same transaction that moves the
        snapshot forward: a crash before the commit records nothing (the next look finds the same changes again), and after it each change is in the
        journal exactly once (the next look no longer sees it). With `only`, changes outside that folder are left for the next full look. Access is checked before anything is listed; the index lock is not held while listing."""
        self._require()
        with self._watch_lock:
            with self._lock:
                known: Snapshot = {
                    r["rel_path"]: (int(r["size"]), r["mtime"], r["kind"], r["version"]) for r in self._conn.execute("SELECT * FROM watch_snapshot")
                }
                cursor = self._meta("feed_cursor") or None
                baseline = self._untracked_local_files() if self.feed is None else {}
                known.update(baseline)
            if yield_to is not None:
                self._transaction(lambda: self._set_meta("scan_state", "running"))
            changes, new_cursor, cut_off = (self.feed or SnapshotFeed(self.scanner, yield_to)).changes(known, cursor)
            if only is not None:
                changes, new_cursor = [c for c in changes if c.rel_path.startswith(f"{only}/")], cursor
            _check_yield(yield_to)
            self._hit("arrival:listed")

            def record() -> None:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO watch_snapshot (rel_path, size, mtime, kind, version) VALUES (?,?,?,?,?)",
                    [(name, *metadata) for name, metadata in baseline.items()],
                )
                for c in changes:
                    _check_yield(yield_to)
                    self._conn.execute(
                        "INSERT INTO arrivals (rel_path, change, size, mtime, kind, version) VALUES (?,?,?,?,?,?)",
                        (c.rel_path, c.change, c.size, c.mtime, c.kind, c.version),
                    )
                    if c.change == "removed":
                        self._conn.execute("DELETE FROM watch_snapshot WHERE rel_path=?", (c.rel_path,))
                    else:
                        self._conn.execute(
                            "INSERT OR REPLACE INTO watch_snapshot (rel_path, size, mtime, kind, version) VALUES (?,?,?,?,?)",
                            (c.rel_path, c.size, c.mtime, c.kind, c.version),
                        )
                    self._hit("arrival:staged")
                _check_yield(yield_to)
                self._hit("arrival:recorded")  # a failure here rolls the whole look back
                self._set_meta("feed_cursor", new_cursor or "")
                self._set_meta("scan_cut_off", "1" if cut_off else "0")
                self._set_meta("scan_state", "done")

            self._transaction(record)
            return len(changes)

    def apply_arrivals(self, max_events: int = ARRIVAL_BATCH, *, yield_to: Callable[[], bool] | None = None) -> int:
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
                if yield_to is not None and yield_to():
                    break  # leave this durable entry for the next round
                self._require()
                self._hit("arrival:before")
                self._transaction(functools.partial(self._apply_arrival, row))
                applied += 1
        return applied

    def _apply_arrival(self, row: Any) -> None:
        if row["change"] == "removed":
            self._conn.execute("DELETE FROM postings WHERE key=?", (row["rel_path"],))
            self._conn.execute("DELETE FROM docs WHERE rel_path=?", (row["rel_path"],))  # a source that is gone is gone: its text and passages with it
        elif row["change"] == "withheld":
            self._withhold_paths([(row["rel_path"],)])
        else:
            self._note_file(Found(row["rel_path"], int(row["size"]), row["mtime"], row["kind"], row["version"]), int(self._meta("generation", "0")))
        self._hit("arrival:mid_commit")
        self._set_meta("arrival_cursor", str(row["seq"]))
        self._set_meta("arrivals_applied", str(int(self._meta("arrivals_applied", "0")) + 1))
        self._conn.execute("DELETE FROM arrivals WHERE seq <= ?", (row["seq"],))

    def arrivals_queued(self) -> int:
        """How many noticed changes are not yet applied (a count only)."""
        with self._lock:
            return int(self._conn.execute("SELECT count(*) AS n FROM arrivals").fetchone()["n"])

    # -- indexing: extract and store, a bounded slice at a time, newest first ------------------------------------------------------------------------
    def run(self, max_docs: int = 10, *, yield_to: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Index at most `max_docs` pending documents, newest first, then return, so an interactive request is never queued behind a whole ingestion. Stops early, saying
        so, when cancelled or when the disk is nearly full; neither fails a document."""
        self._require()
        done = 0
        with self._lock:
            if self.free_bytes() < MIN_FREE_BYTES:
                # Even an idle index must report that it cannot accept new files.
                self._set_pause("disk_pressure")
                return {"indexed_now": 0, **self.coverage()}
            self._set_pause(None)
        for rel_path in self._pending(max_docs):
            self._require()  # withdrawn or lost between two documents: the next one is not touched
            if self.cancelled.is_set():
                self._set_pause("cancelled")
                break
            if self.free_bytes() < MIN_FREE_BYTES:
                self._set_pause("disk_pressure")
                break
            if yield_to is not None and yield_to():
                break  # this item remains pending for a later slice
            try:
                self._index_one(rel_path, yield_to=lambda: self.cancelled.is_set() or bool(yield_to and yield_to()))
            except ExtractionDeferred:
                if self.cancelled.is_set():
                    self._set_pause("cancelled")
                break  # leave this document pending; do not make a scheduling decision look like a broken file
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

    def _grant_retained(self, grant: str | None) -> bool:
        """True when the source still holds the grant this document was read under."""
        return grant is not None and self.source_type in self._access.retain_granted({self.source_type: grant})

    def _index_one(self, rel_path: str, *, yield_to: Callable[[], bool] | None = None) -> None:
        self._hit("doc:before")
        status, reason, data = "indexed", None, None
        extracted: Extracted | None = None
        review_pages: tuple[int, ...] = ()
        raw: bytes | None = None
        grant = self._access.grant_id(self.source_type) if isinstance(self._access, SourceAccess) else None
        try:
            raw = self.scanner.read(rel_path)
            suffix = PurePosixPath(rel_path).suffix.lower()
            extractor = EXTRACTORS.get(suffix)
            if extractor is None:
                raise ExtractionError("unsupported_format")
            data = hashlib.sha256(raw).hexdigest()
            extracted = extract_binary(suffix, raw, yield_to=yield_to) if suffix in BINARY_FORMATS else extractor.extract(raw)
            status, reason, review_pages = _extraction_flags(extracted)
        except ExtractionError as error:
            status, reason = ("unsupported" if error.reason == "unsupported_format" else "failed"), error.reason
            review_pages = error.review_pages
            if reason != "ocr_required":
                data = None
        scan = raw is not None and suffix == ".pdf" and bool(review_pages or reason == "ocr_required")  # its words are read on this Mac
        if raw is not None and scan and (seen := picture_text.read_pictures(raw, suffix, review_pages)):
            text = f"{extracted.text if extracted else ''}\n\n{picture_text.MARK}\n{seen}".strip()
            extracted, data = Extracted(text, paragraph_blocks(text)), hashlib.sha256(raw).hexdigest()
            status, reason, review_pages = "indexed", None, ()
        candidates = self._prepare_ocr(raw, review_pages, grant, yield_to) if raw is not None and review_pages else {}
        self._hit("doc:extracted")
        if candidates and isinstance(self._access, SourceAccess) and not self._grant_retained(grant):
            raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])
        details = _document_details_json(rel_path, raw, status, data, extracted)
        self._transaction(lambda: self._store(rel_path, status, reason, data, extracted, review_pages, candidates, details=details))
        self._hit("doc:after_commit")

    def _prepare_ocr(
        self,
        raw: bytes,
        pages: tuple[int, ...],
        grant: str | None,
        yield_to: Callable[[], bool] | None,
    ) -> dict[str, list[dict[str, Any]]]:
        worker = self._automatic_ocr
        if worker is None:
            return {}

        def check() -> bool:
            self._require()
            if isinstance(self._access, SourceAccess) and not self._grant_retained(grant):
                raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])
            return self.cancelled.is_set() or (yield_to is not None and yield_to())

        candidates = {}
        for page in pages[:OCR_MAX_PAGES_PER_DOCUMENT]:
            if check():
                raise ExtractionDeferred
            try:
                lines = worker(raw, page, check)
            except ExtractionError:
                continue  # no native result is safer than invented or unfinished derived text
            if check():
                raise ExtractionDeferred
            if lines:
                candidates[str(page)] = lines
        return candidates

    def _store(  # noqa: PLR0913 - one column per field of the stored document; the detail is the last argument
        self,
        rel_path: str,
        status: str,
        reason: str | None,
        content_sha: str | None,
        extracted: Extracted | None,
        review_pages: tuple[int, ...] = (),
        ocr_candidates: dict[str, list[dict[str, Any]]] | None = None,
        *,
        details: str | None = None,
    ) -> None:
        text = json_blocks = created = pages = None
        if extracted is not None:
            text, json_blocks, created = extracted.text, json.dumps(extracted.blocks), extracted.created
            pages = json.dumps(extracted.pages) if extracted.pages else None
        changed = self._conn.execute(
            "UPDATE docs SET status=?, reason=?, content_sha=?, text=?, blocks=?, created=?, pages=?, review_pages=?, ocr_candidates=?, details=? WHERE rel_path=? AND status='pending'",
            (
                status,
                reason,
                content_sha,
                text,
                json_blocks,
                created,
                pages,
                json.dumps(review_pages) if review_pages else None,
                json.dumps(ocr_candidates) if ocr_candidates else None,
                details,
                rel_path,
            ),
        ).rowcount
        if changed and text is not None:
            self._post(rel_path, text)
        if changed and ocr_candidates:
            self._post_ocr(source_id_for(rel_path), ocr_candidates)
        self._hit("doc:mid_commit")

    def _discard_cached_text(self) -> None:
        self._conn.execute(
            f"UPDATE docs SET status='pending', reason=NULL, content_sha=NULL, text=NULL, blocks=NULL, details=NULL, pages=NULL, created=NULL, review_pages=NULL, ocr_candidates=NULL WHERE {_SEARCHABLE}"  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        )

    # -- the owner revokes the designation: nothing stays behind ------------------------------------------------------------------------------------
    def purge(self) -> None:
        """Drop every indexed text, passage and status. Used when the source is revoked or re-designated: a new grant starts from an empty index and a fresh scan."""

        def wipe() -> None:
            self._conn.execute("DELETE FROM docs")
            self._conn.execute("DELETE FROM postings")
            self._conn.execute("DELETE FROM arrivals")  # the watcher's journal and snapshot go too: a new grant starts from nothing
            self._conn.execute("DELETE FROM watch_snapshot")
            self._conn.execute("DELETE FROM meta")

        with self._lock:
            self._transaction(wipe, guarded=False)  # a revocation must always be able to purge
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # the WAL's copies of the purged pages go to the file and the WAL is reset
            self.scanner._max_files = MAX_FILES

    def _follow_folder_file(self) -> None:
        """Owner setting (Settings page, no restart): if the saved folder file names another existing folder, move the index there. A missing or unreadable file changes nothing."""
        if self._folder_file is None:
            return
        try:
            first = self._folder_file.read_text(encoding="utf-8").splitlines()[0].strip()
        except (OSError, IndexError, UnicodeDecodeError):
            return
        wanted = Path(first)
        if not wanted.is_absolute() or wanted.resolve() == self.scanner.root:
            return
        try:
            self.move_to(wanted)
        except ValueError:
            return

    def move_to(self, root: Path) -> None:
        """Point this index at another folder (owner decision 22 Dec 2026: the chat follows the folder saved in Settings without a restart).
        The old folder's index is purged first, so nothing from the old folder is answered from the new one; the next scan indexes the new folder."""
        if not root.is_dir():
            raise ValueError("the documents folder must be an existing folder")
        if root.resolve() == self.scanner.root:  # the same folder saved again: nothing moves, the index stays
            return
        with self._lock:
            self.purge()
            self.scanner.root = root.resolve()

    # -- coverage: what was searched, and what was not --------------------------------------------------------------------------------------------------
    def _coverage_facts(self) -> dict[str, Any]:
        """The counts and scan state behind the coverage report, read in one pass. Caller holds the lock."""
        counts = {r["status"]: r["n"] for r in self._conn.execute("SELECT status, count(*) AS n FROM docs WHERE status != 'unobserved' GROUP BY status")}
        reasons = {r["reason"]: r["n"] for r in self._conn.execute("SELECT reason, count(*) AS n FROM docs WHERE reason IS NOT NULL GROUP BY reason")}
        failed_reasons = {
            r["reason"]: r["n"]
            for r in self._conn.execute("SELECT reason, count(*) AS n FROM docs WHERE status='failed' AND reason IS NOT NULL GROUP BY reason")
        }
        missing = self._conn.execute("SELECT count(*) AS n FROM docs WHERE mtime IS NULL AND status NOT IN ('failed','unobserved')").fetchone()["n"]
        newest = self._conn.execute("SELECT max(mtime) AS t FROM docs WHERE status='indexed'").fetchone()["t"]
        queued = int(self._conn.execute("SELECT count(*) AS n FROM arrivals").fetchone()["n"])
        listing_finished = self._meta("scan_state") == "done"
        limited = listing_finished and self._meta("scan_cut_off") == "1"
        # an arrival noticed but not yet applied means the index does not yet reflect the folder
        scan_done = listing_finished and not limited and queued == 0
        paused = self._meta("paused") or None
        return {
            "counts": counts,
            "reasons": reasons,
            "failed_reasons": failed_reasons,
            "missing": missing,
            "newest": newest,
            "queued": queued,
            "limited": limited,
            "scan_done": scan_done,
            "paused": paused,
        }

    def coverage(self) -> dict[str, Any]:
        """Return a coverage report of the indexed documents."""
        with self._lock:
            # Cached until this connection changes a row (every index write, scan, arrival and pause is one); the generation alone does not cover status writes.
            revision = self._conn.total_changes
            if self._coverage_cache is not None and self._coverage_cache[0] == revision:
                return dict(self._coverage_cache[1])
            facts = self._coverage_facts()
        counts, reasons, failed_reasons = facts["counts"], facts["reasons"], facts["failed_reasons"]
        missing, newest, queued = facts["missing"], facts["newest"], facts["queued"]
        limited, scan_done, paused = facts["limited"], facts["scan_done"], facts["paused"]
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
            **({"coverage_limited": True} if limited else {}),
            **({"listing_limit": self.scanner.file_limit} if limited and self.scanner.file_limit > 0 else {}),
            "paused": paused,
            "arrivals_queued": queued,
            "newest_ts": None if newest is None else float(newest),  # seconds since the epoch, UTC: compared as numbers, formatted only for display
        }
        out["complete"] = scan_done and paused is None and out["pending"] == 0 and out["unsupported"] == 0 and out["failed"] == 0
        self._coverage_cache = (revision, dict(out))
        return out

    def fingerprints(self) -> dict[str, tuple[str, str | None]] | None:
        """UC-005: every indexed item's content hash and modification time, by source id (no content). None while this source is not permitted."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            rows = self._conn.execute("SELECT source_id, content_sha, mtime FROM docs WHERE status='indexed'").fetchall()
        return {r["source_id"]: (str(r["content_sha"]), _dated(r["mtime"])) for r in rows}

    def reading_items(self) -> dict[str, tuple[str, str | None, bool]] | None:
        """Every item with text the ledger can read, scanned pages the owner reviewed included: id -> (version, time, whether the file is only
        partly readable). None while this source is not permitted."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            rows = self._conn.execute(f"SELECT source_id, content_sha, mtime, status FROM docs WHERE {_SEARCHABLE}").fetchall()  # nosec B608 - fixed SQL
            reviewed = (
                self._conn.execute(
                    "SELECT r.evidence_id, r.draft_digest, d.mtime FROM ocr_reviewed r JOIN docs d USING(source_id) WHERE r.scan_version=d.content_sha"
                ).fetchall()
                if self.ocr_drafts_available
                else []
            )
        found = {r["source_id"]: (str(r["content_sha"]), _dated(r["mtime"]), r["status"] != "indexed") for r in rows}
        return found | {r["evidence_id"]: (str(r["draft_digest"]), _dated(r["mtime"]), False) for r in reviewed}

    def with_words(self, words: Sequence[str], limit: int) -> tuple[list[str], bool]:
        """The source ids of the readable documents that contain any of these words, newest first, and whether there are more than `limit`. Text the
        owner confirmed from a scan counts; an unconfirmed scan does not. Ids only: `get` checks permission and the file again before any text is used."""
        if not self._access.permitted(self.source_type) or not words:
            return [], False
        marks = ",".join("?" for _ in words)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT DISTINCT d.source_id, d.mtime FROM postings p JOIN docs d ON d.rel_path=p.key WHERE p.term IN ({marks}) "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                f"AND {_SEARCHABLE} ORDER BY COALESCE(d.mtime,0.0) DESC, d.source_id LIMIT ?",
                (*words, limit + 1),
            ).fetchall()
            found = [row["source_id"] for row in rows]
            if self.ocr_drafts_available:
                scans = self._conn.execute(
                    f"SELECT DISTINCT r.evidence_id FROM ocr_postings p JOIN ocr_reviewed r USING(source_id,page) WHERE p.term IN ({marks}) "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                    "ORDER BY r.evidence_id LIMIT ?",
                    (*words, limit + 1),
                ).fetchall()
                found += [row["evidence_id"] for row in scans]
        return found[:limit], len(found) > limit

    # -- triage: which files could not be read, and why (codes only, never a name or any content) ------------------------------------------------------
    def unreadable(self, limit: int = TRIAGE_LIMIT, *, offset: int = 0) -> tuple[list[dict[str, Any]], bool]:
        """Each file the index could not read (failed or unsupported), as its opaque id, a format code from its extension, its reason code, size and modification time;
        and whether there were more than `limit`. Nothing of its name or content is returned. Empty unless access is current right now."""
        if not self._access.permitted(self.source_type):
            return [], False
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id, rel_path, reason, size, mtime, review_pages, content_sha FROM docs WHERE status IN ('failed','unsupported') ORDER BY (mtime IS NULL), mtime DESC, source_id LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        items = [
            {
                "file_id": r["source_id"],
                "format": FORMAT_OF.get(PurePosixPath(r["rel_path"]).suffix.lower(), "other"),
                "reason_code": TRIAGE_REASON.get(r["reason"] or "", "extraction_failed"),
                "size_bytes": int(r["size"]),
                "modified": iso_utc(r["mtime"]),
                **_review_page_details(r["review_pages"]),
                **({"scan_version": r["content_sha"]} if r["reason"] == "ocr_required" and r["content_sha"] else {}),
            }
            for r in rows[:limit]
        ]
        return items, len(rows) > limit

    def _post_ocr(self, source_id: str, candidates: dict[str, list[dict[str, Any]]]) -> None:
        for page, lines in candidates.items():
            tokens = terms(" ".join(line["text"] for line in lines))[:_OCR_POSTINGS_PAGE_LIMIT]
            self._conn.executemany("INSERT INTO ocr_postings(term,source_id,page) VALUES(?,?,?)", [(word, source_id, int(page)) for word in tokens])

    @property
    def ocr_drafts_available(self) -> bool:
        """Report whether automatic OCR drafts are available for the document source."""
        return self._automatic_ocr is not None and self._access.permitted(self.source_type)

    def search_ocr_drafts(self, query: str) -> list[dict[str, Any]]:
        """Search derived text separately. This route never supplies evidence to a generated answer."""
        self._require()
        wanted = terms(query)[:OCR_SEARCH_MAX_TERMS]
        if not wanted or not self.ocr_drafts_available:
            return []
        marks = ",".join("?" * len(wanted))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT p.source_id,p.page,d.content_sha FROM ocr_postings p JOIN docs d USING(source_id) "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                f"WHERE p.term IN ({marks}) AND d.content_sha IS NOT NULL GROUP BY p.source_id,p.page "
                "HAVING count(*)=? ORDER BY max(d.mtime) DESC,p.source_id,p.page LIMIT ?",
                (*wanted, len(wanted), OCR_SEARCH_MAX_RESULTS),
            ).fetchall()
        found = []
        for row in rows:
            self._require()
            item = self.scan_snapshot(row["source_id"], row["page"], row["content_sha"])
            if item is not None and item[2]:
                wanted_words = set(wanted)
                best = max(item[2], key=lambda line: len(wanted_words.intersection(terms(line["text"]))))
                with self._lock:
                    reviewed = self._checked_ocr(row["source_id"], row["page"], item[1]) == self.ocr_text_digest(item[2])
                found.append(
                    {
                        "file_id": row["source_id"],
                        "page": row["page"],
                        "scan_version": item[1],
                        "excerpt": best["text"][:_OCR_EXCERPT_LIMIT],
                        "confidence": best["confidence"],
                        "region": best["region"],
                        "draft_digest": self.ocr_text_digest(item[2]),  # UC-L05: the owner's confirmation is bound to this exact text
                        **({"better_copy_needed": True} if best["confidence"] < OCR_BETTER_COPY_BELOW else {}),
                        **({"reviewed": True} if reviewed else {}),
                    }
                )
        return found

    def list_documents(self, limit: int = DOCUMENT_LIST_LIMIT) -> list[dict[str, Any]]:
        """The indexed documents, newest first, by file name and modification time only: no text, no passage and no folder path. Needs no query. Raises PermissionRevoked while the documents source is not permitted (the same guard every read uses)."""
        self._require()
        with self._lock:
            rows = self._conn.execute(
                f"SELECT rel_path, mtime FROM docs WHERE {_SEARCHABLE} ORDER BY (mtime IS NULL), mtime DESC, rel_path LIMIT ?",  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                (limit,),
            ).fetchall()
        return [{"source_id": source_id_for(row["rel_path"]), "title": PurePosixPath(row["rel_path"]).name, "modified": iso_utc(row["mtime"])} for row in rows]

    def grouped(self, limit: int = GROUPED_LIMIT) -> list[tuple[str, str, str, str, bool]]:
        """(source id, file name, time, topic, reads as money) of the readable documents, for the grouped Documents page (grouping.py). Each
        version of a document is classified once from its stored text; no file is opened. Raises PermissionRevoked while not permitted."""
        self._require()
        with self._lock:
            rows = self._conn.execute(
                f"SELECT rel_path, mtime, content_sha FROM docs WHERE {_SEARCHABLE} ORDER BY COALESCE(mtime,0.0) DESC, rel_path LIMIT ?",  # nosec B608 - fixed SQL
                (limit,),
            ).fetchall()
            kept = self.__dict__.setdefault("_topics", {})
            out = []
            for row in rows:
                path, key = row["rel_path"], (row["rel_path"], row["content_sha"])
                if key not in kept:
                    text = self._conn.execute("SELECT substr(text, 1, ?) FROM docs WHERE rel_path=?", (GROUPED_CHARS, path)).fetchone()[0]
                    kept[key] = document_topics(PurePosixPath(path).name, str(text or ""))
                topic, money = kept[key]
                out.append((source_id_for(path), PurePosixPath(path).name, str(iso_utc(row["mtime"]) or ""), str(topic), bool(money)))
        return out

    def _store_added_ocr(self, file_id: str, page: int, version: str, lines: list[dict[str, Any]]) -> bool:
        current = self._scan_snapshot_row(file_id)
        if current is None or current["content_sha"] != version:
            return False
        candidates = json.loads(current["ocr_candidates"] or "{}")
        if str(page) not in candidates:
            candidates[str(page)] = lines
            self._conn.execute("UPDATE docs SET ocr_candidates=? WHERE source_id=?", (json.dumps(candidates), file_id))
            self._post_ocr(file_id, candidates)
        return True

    def prepare_selected_ocr(
        self,
        file_id: str,
        page: int,
        version: str,
        grant: str,
        is_owner_current: Callable[[], bool],
        commit_if_current: Callable[[Callable[[], None]], bool],
    ) -> None:
        """A separate owner request may prepare one more page. It never approves its text."""
        if not self.ocr_drafts_available or not is_owner_current():
            return
        snap = self.scan_snapshot(file_id, page, version)
        if snap is None or snap[2]:
            return
        try:
            lines = self._prepare_ocr(snap[0], (page,), grant, lambda: not is_owner_current()).get(str(page))
        except ExtractionDeferred:
            return
        if not lines:
            return
        with self._lock:
            if self.scan_snapshot(file_id, page, version) is None:
                return
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if not self._store_added_ocr(file_id, page, version, lines) or not commit_if_current(lambda: self._conn.execute("COMMIT")):
                    raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def is_ocr_reviewed(self, file_id: str, page: int, version: str, lines: list[dict[str, Any]]) -> bool:
        """Report whether an OCR result for a file page and version has been reviewed by the owner."""
        with self._lock:
            return bool(lines) and self._checked_ocr(file_id, page, version) == self.ocr_text_digest(lines)

    def ocr_review_version(self) -> str:
        """A content-free fence for permission changes while an exact response is serialized."""
        with self._lock:
            return str(self._conn.execute("SELECT revision FROM ocr_review_clock WHERE singleton=1").fetchone()[0])

    def _checked_ocr(self, file_id: str, page: int, version: str) -> str | None:
        row = self._conn.execute(
            "SELECT draft_digest FROM ocr_reviewed WHERE source_id=? AND page=? AND scan_version=?",
            (file_id, page, version),
        ).fetchone()
        return row["draft_digest"] if row is not None else None

    def change_ocr_review(
        self,
        file_id: str,
        page: int,
        version: str,
        digest: str,
        reviewed: bool,
        commit_if_current: Callable[[Callable[[], None]], bool],
    ) -> bool | None:
        """Save review of one unchanged automatic transcript or forget it. Never take text from the request."""
        self._require()
        with self._lock:
            snapshot = self.scan_snapshot(file_id, page, version)
            if snapshot is None or not snapshot[2] or digest != self.ocr_text_digest(snapshot[2]):
                return None

            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if reviewed:
                    self._conn.execute("INSERT OR IGNORE INTO ocr_reviewed VALUES(?,?,?,?,?)", (file_id, page, version, digest, "d" + secrets.token_hex(12)))
                else:
                    self._conn.execute("DELETE FROM ocr_reviewed WHERE source_id=? AND page=?", (file_id, page))
                if not commit_if_current(lambda: self._conn.execute("COMMIT")):
                    raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return reviewed

    @staticmethod
    def ocr_text_digest(lines: list[dict[str, Any]]) -> str:
        # Validated lines cannot contain a newline; joining is unambiguous in UTF-8.
        """Return a digest of the text of OCR lines, for checking reviewed text is unchanged."""
        return sha256_text("\n".join(line["text"] for line in lines))

    def _scan_snapshot_row(self, file_id: str):
        with self._lock:
            return self._conn.execute(
                "SELECT rel_path,content_sha,review_pages,ocr_candidates FROM docs WHERE source_id=? AND status='failed' AND reason='ocr_required'",
                (file_id,),
            ).fetchone()

    def _withdraw_changed_scan(self, file_id: str, expected_version: str, old_row: Any) -> None:
        """A PDF observed with other bytes cannot revive a previous OCR approval even if later restored."""
        with self._lock:
            if self._scan_snapshot_row(file_id) != old_row:
                return

            def remove() -> None:
                self._conn.execute(
                    "UPDATE docs SET status='pending',reason=NULL,content_sha=NULL,text=NULL,blocks=NULL, details=NULL,pages=NULL,"
                    "created=NULL,review_pages=NULL,ocr_candidates=NULL WHERE source_id=? AND content_sha=?",
                    (file_id, expected_version),
                )
                self._conn.execute("DELETE FROM postings WHERE key=?", (old_row["rel_path"],))

            self._transaction(remove)

    def scan_snapshot(self, file_id: str, page: int, expected_version: str) -> tuple[bytes, str, list[dict[str, Any]]] | None:
        """Read only one exact selected PDF already listed for scan review, never a caller path."""
        self._require()
        row = self._scan_snapshot_row(file_id)
        if row is None or row["content_sha"] != expected_version or PurePosixPath(row["rel_path"]).suffix.lower() != ".pdf":
            return None
        if page not in _review_page_details(row["review_pages"]).get("pages_needing_review", []):
            return None
        try:
            raw = self.scanner.read(row["rel_path"])
        except ExtractionError:
            return None
        self._require()
        version = hashlib.sha256(raw).hexdigest()
        if version != row["content_sha"]:
            self._withdraw_changed_scan(file_id, expected_version, row)
            return None
        if self._scan_snapshot_row(file_id) != row:
            return None
        prepared = json.loads(row["ocr_candidates"] or "{}") if self._automatic_ocr is not None else {}
        return raw, version, prepared.get(str(page), [])

    def _unreadable_count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM docs WHERE status IN ('failed','unsupported')").fetchone()[0])

    def retry_unreadable(self, file_id: str, commit_if_current: Callable[[Callable[[], None]], bool]) -> bool:
        """Queue one transient failure without opening a file. Commit under the grant that authorized the queue change."""
        self._require()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                changed = self._conn.execute(
                    "UPDATE docs SET status='pending', reason=NULL WHERE source_id=? AND status='failed' AND reason IN ('unreadable','timeout')",
                    (file_id,),
                ).rowcount

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if commit_if_current(commit):
                    return bool(changed)
                self._conn.execute("ROLLBACK")
                return False
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def unreadable_path(self, file_id: str) -> str | None:
        """The recorded relative path for one failed item. No file is opened here."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            row = self._conn.execute("SELECT rel_path FROM docs WHERE source_id=? AND status IN ('failed','unsupported')", (file_id,)).fetchone()
        if row is None:
            return None
        relative = str(row["rel_path"])
        path = PurePosixPath(relative)
        if path.is_absolute() or ".." in path.parts or not relative.isprintable() or len(relative) > TRIAGE_PATH_LIMIT:
            return None
        return relative

    # -- the source store: what a citation is checked against ------------------------------------------------------------------------------------------
    def _reviewed_row(self, source_id: str):
        with self._lock:
            return self._conn.execute(
                "SELECT r.*,d.rel_path,d.mtime FROM ocr_reviewed r JOIN docs d USING(source_id) WHERE r.evidence_id=? AND r.scan_version=d.content_sha",
                (source_id,),
            ).fetchone()

    def _get_reviewed(self, source_id: str) -> StoredSource | None:
        if not self.ocr_drafts_available:
            return None
        row = self._reviewed_row(source_id)
        if row is None:
            return None
        try:
            item = self.scan_snapshot(row["source_id"], row["page"], row["scan_version"])
        except PermissionRevoked:
            return None
        if item is None or not item[2] or self.ocr_text_digest(item[2]) != row["draft_digest"] or self._reviewed_row(source_id) != row:
            return None
        lines = [line["text"] for line in item[2]]
        start, blocks = 0, []
        for line in lines:
            blocks.append((start, start + len(line)))
            start += len(line) + 1
        return StoredSource(
            source_id,
            self.source_type,
            "\n".join(lines),
            page_starts=(0,) * row["page"],
            blocks=tuple(blocks),
            sensitivity=self.label,
            dated=_dated(row["mtime"]),
            form="reviewed_ocr",
        )

    def _reviewed_matches(self, words: Sequence[str]) -> list[dict[str, Any]]:
        if not self.ocr_drafts_available:
            return []
        marks = ",".join("?" * len(words))
        with self._lock:
            rows = self._conn.execute(
                "SELECT r.evidence_id,r.page,count(*) AS matches FROM ocr_postings p JOIN ocr_reviewed r USING(source_id,page) "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                f"WHERE p.term IN ({marks}) GROUP BY r.evidence_id,r.page ORDER BY matches DESC,r.evidence_id LIMIT ?",
                (*words, RESULT_LIMIT * 4),
            ).fetchall()
        found = []
        for row in rows:
            source = self._get_reviewed(row["evidence_id"])
            if source is None:
                continue
            for start, end in source.blocks:
                text = source.text[start:end]
                if not set(words).intersection(_tokens(text)):
                    continue
                found.append(
                    {
                        "evidence": {
                            "source_id": source.source_id,
                            "source_type": self.source_type,
                            "version_sha256": source.version_sha256,
                            "locator": {"kind": "page", "page": row["page"]},
                            "span": {"start": start, "end": end},
                        },
                        "text": text,
                    }
                )
        return found

    def details(self, source_id: str) -> dict[str, str] | None:
        """Every detail stored for one indexed document (file facts, counts and its own properties), or None when there is none."""
        with self._lock:
            row = self._conn.execute("SELECT details FROM docs WHERE source_id=?", (source_id,)).fetchone()
        return None if row is None or row[0] is None else json.loads(row[0])

    def get(self, source_id: str) -> StoredSource | None:
        """The source as it was indexed, but only while the file on disk still has exactly the indexed bytes. Changed, deleted, replaced by a link or unreadable: None (fail closed)."""
        if not self._access.permitted(self.source_type):
            return None  # not permitted now: no stored text and no byte on disk is touched
        with self._lock:
            row = self._conn.execute(f"SELECT * FROM docs WHERE source_id=? AND {_SEARCHABLE}", (source_id,)).fetchone()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        if row is None:
            return self._get_reviewed(source_id)
        if not self._current(row):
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
            title=PurePosixPath(row["rel_path"]).name,  # DOC-04: the file name the owner knows the document by
        )

    def reveal_path(self, source_id: str, version_sha256: str) -> str | None:
        """Owner-only callers can reveal the exact vetted original, never an arbitrary location."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            row = self._conn.execute(f"SELECT * FROM docs WHERE source_id=? AND {_SEARCHABLE}", (source_id,)).fetchone()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        if row is None:
            selected = self._get_reviewed(source_id)
            mapped = self._reviewed_row(source_id)
            if selected is None or selected.version_sha256 != version_sha256 or mapped is None:
                return None
            relative, original = PurePosixPath(mapped["rel_path"]), mapped["source_id"]
        elif sha256_text(row["text"]) != version_sha256 or not self._current(row):
            return None
        else:
            relative, original = PurePosixPath(row["rel_path"]), source_id
        return self._vetted_path(relative, original)

    def original_path(self, source_id: str, content_sha: str) -> str | None:
        """The original behind one source id while its bytes on disk are still exactly the version `content_sha` names; None otherwise."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM docs WHERE source_id=? AND content_sha=?", (source_id, content_sha)).fetchone()
        return None if row is None or not self._current(row) else self._vetted_path(PurePosixPath(row["rel_path"]), source_id)

    def _vetted_path(self, relative: PurePosixPath, original: str) -> str | None:
        if relative.is_absolute() or ".." in relative.parts or source_id_for(str(relative)) != original:
            return None
        path = str(self.scanner.root.joinpath(*relative.parts))
        return path if path.isprintable() and len(path.encode("utf-8")) <= MAX_REVEAL_PATH and self._access.permitted(self.source_type) else None

    def _content_sha(self, rel_path: str) -> str:
        """The SHA-256 of the file's bytes now. A hash read once is reused only for the same device, inode, size, mtime and ctime identity;
        a replacement or rewrite invalidates the cache, even when size and mtime are preserved."""
        before = self.scanner.stat_file(rel_path)
        key = (rel_path, _file_version(before))
        cached = self._hash_cache.get(key)
        if cached is not None:
            return cached
        digest = hashlib.sha256(self.scanner.read(rel_path)).hexdigest()
        after = self.scanner.stat_file(rel_path)
        if _file_version(after) == key[1]:
            if len(self._hash_cache) >= HASH_CACHE_LIMIT:
                self._hash_cache.clear()
            self._hash_cache[key] = digest
        return digest

    def _seen_unchanged(self, row: Any) -> bool:
        """Whether a file still has the size and time it was indexed with: enough to search it without reading it again. Reading every large scan in full made the first question
        after a start wait for the whole disk. A file that differs is read; and what an answer cites is always compared byte for byte (`get`) before it is delivered."""
        try:
            now = self.scanner.stat_file(row["rel_path"])
        except PermissionRevoked:
            return False
        except ExtractionError:
            return self._current(row)
        if (
            now.st_size == row["size"]
            and row["mtime"] is not None
            and abs(now.st_mtime - row["mtime"]) < SAME_TIME
            and row["version"] is not None
            and _file_version(now) == row["version"]
        ):
            return self._access.permitted(self.source_type)
        if now.st_size != row["size"]:  # certainly other bytes: withdraw without reading, so the bounded reread is what waits for the disk
            return self._withdraw_version(row)
        return self._current(row)

    def _current(self, row: Any) -> bool:
        try:
            if self._content_sha(row["rel_path"]) == row["content_sha"]:
                return self._access.permitted(self.source_type)
        except PermissionRevoked:
            return False
        except ExtractionError:
            pass  # an unreadable old version cannot still count as searched
        return self._withdraw_version(row)

    def _withdraw_version(self, row: Any) -> bool:
        """The indexed text no longer matches the file: stop answering from it. Always False (not current)."""
        try:
            self._transaction(functools.partial(self._mark_unconfirmed, row))
        except PermissionRevoked:
            return False  # the revocation path owns this store now
        return False

    def _mark_unconfirmed(self, row: Any) -> None:
        """Withdraw only the matching derived version. Leave the owner's original untouched."""
        changed = self._conn.execute(
            f"UPDATE docs SET status='pending', reason=NULL, content_sha=NULL, text=NULL, blocks=NULL, details=NULL, pages=NULL, created=NULL, review_pages=NULL, ocr_candidates=NULL "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
            f"WHERE source_id=? AND content_sha=? AND seen_gen=? AND {_SEARCHABLE}",
            (row["source_id"], row["content_sha"], row["seen_gen"]),
        ).rowcount
        if changed:
            self._conn.execute("DELETE FROM postings WHERE key=?", (row["rel_path"],))
            self._withdrawn.add(row["rel_path"])

    def reread_withdrawn(self, *, yield_to: Callable[[], bool] | None = None) -> bool:
        """DOC-03: read again, now, every file a search just found changed, one file at a time within this one pass.
        Before every file the pass checks for a cancel, low free space and a foreground request (`yield_to`), so no more than the file in hand is read after any of them.
        A stop (or an extraction that defers) keeps the unread rest pending: the rows stay `pending` in the index, so coverage and status keep counting them until a later pass reads them.
        A file that is gone is dropped."""
        self._require()
        with self._lock:
            paths = sorted(self._withdrawn)
            self._withdrawn.clear()
        read = False
        position = 0

        def stop() -> bool:
            return self.cancelled.is_set() or self.free_bytes() < MIN_FREE_BYTES or (yield_to is not None and yield_to())

        try:
            while position < len(paths):
                self._require()
                if stop():
                    break
                rel_path = paths[position]
                position += 1
                if self._reread_one(rel_path, yield_to=stop):
                    read = True
        except ExtractionDeferred:
            pass  # the file that deferred stays pending for index maintenance; the files after it are kept below
        finally:
            if position < len(paths):
                with self._lock:
                    self._withdrawn.update(paths[position:])
        return read

    def _reread_one(self, rel_path: str, *, yield_to: Callable[[], bool] | None = None) -> bool:
        """Index one changed file again from its current bytes. False when it is gone."""
        try:
            found = self.scanner.root.joinpath(rel_path).lstat()
        except OSError:
            return False
        with self._lock:
            self._transaction(
                functools.partial(
                    self._conn.execute, "UPDATE docs SET size=?, mtime=? WHERE rel_path=? AND status='pending'", (found.st_size, found.st_mtime, rel_path)
                )
            )
        self._index_one(rel_path, yield_to=yield_to)
        return True

    # -- the retriever: a ranked search over what is indexed so far -------------------------------------------------------------------------------------
    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        """Passages (one block each, exact span and locator) from the indexed documents, best match first, newest first among equals. Only for this index's own source type.
        Documents that changed on disk since they were indexed are skipped, never answered from their old text."""
        words = question_terms(query)
        if source_type != self.source_type or not words:
            return []
        self._require()
        self._follow_folder_file()
        weights = self._weights(words)
        ordinary = self._rank(
            weights,
            self._scored(weights, "JOIN docs d ON d.rel_path=p.key", "d.mtime"),
            self._fetch,
            self._block_passages,
            lambda row: (-(row["mtime"] or 0.0), row["rel_path"]),
            self._seen_unchanged,
            self._around,
        )
        reviewed = self._reviewed_matches(words)
        if not reviewed:
            return ordinary
        wanted = set(words)
        return sorted([*ordinary, *reviewed], key=lambda hit: -len(wanted.intersection(_tokens(hit["text"]))))[:RESULT_LIMIT]

    def _fetch(self, keys: list[str]) -> list[Any]:
        rows: list[Any] = []
        with self._lock:
            for at in range(0, len(keys), FETCH_CHUNK):
                part = keys[at : at + FETCH_CHUNK]
                rows += self._conn.execute(f"SELECT * FROM docs WHERE {_SEARCHABLE} AND rel_path IN ({','.join('?' for _ in part)})", part).fetchall()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        return rows

    def _block_passages(self, row: Any) -> Iterator[dict[str, Any]]:
        pages = json.loads(row["pages"] or "[]")
        version = sha256_text(row["text"])  # one hash per document, shared by all its passages
        for number, (start, end) in enumerate(json.loads(row["blocks"])):
            yield self._passage(row, number, start, end, bisect.bisect_right(pages, start) if pages else None, version=version)

    def _around(self, row: Any, passages: list[dict[str, Any]], scores: list[float], window: int) -> list[dict[str, Any]]:
        """The best passage with the text around it, up to `window` characters: a heading matches the question, and the price or date stands in the lines below it. A record of a
        table stands alone, and a window never leaves its page. Other passages of the item that match nearly as well follow."""
        if PurePosixPath(row["rel_path"]).suffix.lower() in _RECORDS:
            return [
                passage for _, _, passage in sorted((-score, n, passage) for n, (score, passage) in enumerate(zip(scores, passages, strict=True)) if score > 0)
            ]
        out: list[dict[str, Any]] = []
        taken: set[int] = set()
        for number in sorted(range(len(passages)), key=lambda n: (-scores[n], n)):
            if number in taken or scores[number] <= 0 or scores[number] < NEARLY * max(scores) or len(out) == WINDOWS:
                continue
            first = last = number
            page = passages[number]["evidence"]["locator"].get("page")

            def fits(at: int, low: int, high: int, page: int | None = page) -> bool:
                inside = 0 <= at < len(passages) and at not in taken and passages[at]["evidence"]["locator"].get("page") == page
                return inside and passages[high]["evidence"]["span"]["end"] - passages[low]["evidence"]["span"]["start"] <= window

            grown = True
            while grown:
                grown = False
                if fits(last + 1, first, last + 1 if last + 1 < len(passages) else last):
                    last, grown = last + 1, True
                if fits(first - 1, max(0, first - 1), last):
                    first, grown = first - 1, True
            taken.update(range(first, last + 1))
            out.append(passages[number] if first == last else self._joined(row, passages[first], passages[last]))
        return out

    @staticmethod
    def _joined(row: Any, first: dict[str, Any], last: dict[str, Any]) -> dict[str, Any]:
        """One exact stretch of the text from the start of one passage to the end of a later one."""
        start, end = first["evidence"]["span"]["start"], last["evidence"]["span"]["end"]
        place = first["evidence"]["locator"] if first["evidence"]["locator"]["kind"] == "page" else {"kind": "span_only"}
        return {"evidence": {**first["evidence"], "locator": place, "span": {"start": start, "end": end}}, "text": row["text"][start:end]}

    def _indexed(self) -> Iterator[Any]:
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM docs WHERE {_SEARCHABLE} ORDER BY (mtime IS NULL), mtime DESC, rel_path").fetchall()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        return iter(rows)

    def _passage(self, row: Any, number: int, start: int, end: int, page: int | None = None, *, version: str | None = None) -> dict[str, Any]:
        """One exact passage: a PDF page, a Word paragraph, a delimited record, or another text block. `version` is the document's text hash when the caller has it already."""
        evidence = {
            "source_id": row["source_id"],
            "source_type": self.source_type,
            "version_sha256": version if version is not None else sha256_text(row["text"]),
            "locator": {"kind": "page", "page": page} if page is not None else {"kind": "block", "block": number},
            "span": {"start": start, "end": end},
        }
        return {"evidence": evidence, "text": row["text"][start:end]}
