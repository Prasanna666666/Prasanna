"""Direct search of a folder of text files. No index, no cache: each search reads the files (requirements: docs/REQUIREMENTS.md rows SRC-01, SRC-03, SRC-04)."""

from __future__ import annotations

import io
import os
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from atlas_query import QueryError, compile_query

ALLOWED = (".txt", ".md", ".pdf", ".docx")
MAX_WORD_XML_BYTES = 50 * 1024 * 1024  # uncompressed size limit for the document text (guards against zip bombs)
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_QUERY_CHARS = 300


@dataclass
class Hit:
    """One search hit: its file, line or page number, and a short excerpt."""

    file: str
    line: int  # line number in a text file; page number in a PDF (see `where`)
    excerpt: str
    where: str = "line"  # "line" or "page"


@dataclass
class Result:
    """The outcome of a search: its state, hits and any reason it was refused."""

    state: str  # "results" | "no_results" | "partial" | "partial_no_results" | "refused"
    hits: list[Hit] = field(default_factory=list)
    reason: str = ""  # why a search was refused (shown to the owner)
    unreadable: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    read: int = 0  # files searched in full; unreadable, partly readable and over-limit files are never counted here
    notice: str = ""  # shown to the owner: which files were not read and why
    over_bound: int = 0  # files not read because a bounded look reached its file or byte limit
    listing_limit: int = 0  # the entry limit, set only when the listing of the folder stopped there with more left
    unsupported: int = 0  # visible files listed that are in a format the search cannot read
    unlisted: list[str] = field(default_factory=list)  # folders that could not be listed: nothing in them was looked at


def _list(folder: Path, max_entries: int | None, unlisted: list[str]) -> tuple[list[Path], int, bool]:
    """One walk of the folder: (files to search, visible files in other formats, stopped early). Names only, nothing is opened.
    Every entry listed, hidden ones and folders included, counts towards `max_entries`, and no directory is listed past it.
    Folders nearest the top are listed first. Links are never followed or counted. A folder that cannot be listed, wholly or part way, is named in `unlisted`."""
    found: list[Path] = []
    other = listed = 0
    pending = deque([folder])
    while pending:
        below: list[Path] = []
        current = pending.popleft()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if max_entries is not None and listed >= max_entries:
                        return _in_order(folder, found), other, True
                    listed += 1
                    if entry.name.startswith(".") or entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        below.append(Path(entry.path))
                    elif Path(entry.name).suffix.lower() in ALLOWED:
                        found.append(Path(entry.path))
                    else:
                        other += 1
        except OSError:
            unlisted.append(current.relative_to(folder).as_posix() if current != folder else "the chosen folder")
        pending.extend(sorted(below))
    return _in_order(folder, found), other, False


def _in_order(folder: Path, files: list[Path]) -> list[Path]:
    return sorted(files, key=lambda p: p.relative_to(folder).as_posix())


def _pdf_pages(path: Path | io.BytesIO) -> list[str]:
    """Text of each page that has a text layer. A PDF with no text layer (a scan) yields no pages and is reported as unreadable."""
    from pypdf import PdfReader

    reader = PdfReader(str(path) if isinstance(path, Path) else path)
    if reader.is_encrypted:
        raise ValueError("encrypted")
    return [page.extract_text() or "" for page in reader.pages]


def _docx_paragraphs(path: Path | io.BytesIO) -> list[str]:
    """The text of each paragraph of a Word document (word/document.xml). Raises if the file is not a readable .docx."""
    import zipfile

    from defusedxml import ElementTree

    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > MAX_WORD_XML_BYTES:
            raise ValueError("too large")
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    return ["".join(t.text or "" for t in para.iter(WORD_NS + "t")) for para in root.iter(WORD_NS + "p")]


def _docx_units(path: Path | io.BytesIO) -> list[tuple[int, str, str]] | None:
    try:
        paragraphs = _docx_paragraphs(path)
    except Exception:  # noqa: BLE001  (a damaged or encrypted Word file is reported, never guessed)
        return None
    units = [(n, text, "paragraph") for n, text in enumerate(paragraphs, start=1) if text.strip()]
    return units or None


def _pdf_units(path: Path | io.BytesIO) -> tuple[list[tuple[int, str, str]], bool] | None:
    """(units, complete): complete is False when some page has no text layer (an image-only page), so it was not searched."""
    try:
        pages = _pdf_pages(path)
    except Exception:  # noqa: BLE001  (an unreadable PDF is reported, never guessed)
        return None
    if not any(p.strip() for p in pages):
        return None  # no text layer: a scan is not searched
    units = [(n, line, "page") for n, page in enumerate(pages, start=1) for line in page.splitlines()]
    return units, all(p.strip() for p in pages)


def _text_units(path: Path) -> tuple[list[tuple[int, str, str]], bool] | None:
    """((number, line, kind) for every line of a readable file, complete), or None if it cannot be read. Only a PDF can be incomplete."""
    suffix = path.suffix.lower()
    if suffix == ".docx":
        units = _docx_units(path)
        return None if units is None else (units, True)
    if suffix == ".pdf":
        return _pdf_units(path)
    try:
        text = path.read_bytes().decode("utf-8")
    except (UnicodeDecodeError, OSError):  # a file the owner's account cannot read is reported as unreadable, the search goes on
        return None
    return [(n, line, "line") for n, line in enumerate(text.splitlines(), start=1)], True


def _ranked(files: list[Path], prefer: list[str]) -> list[Path]:
    """Files whose name holds a preferred word first, then the most recently changed."""

    def key(path: Path) -> tuple[bool, float]:
        try:
            changed = path.stat().st_mtime
        except OSError:
            changed = 0.0
        name = path.name.casefold()
        return not any(word in name for word in prefer), -changed

    return sorted(files, key=key)


def _within_bounds(
    folder: Path, files: list[Path], result: Result, max_files: int | None, max_bytes: int | None, max_seconds: float | None, first: tuple[int, int]
) -> Iterator[tuple[Path, str]]:
    """The files to read, in order. A file that is too large, past a bound of this look or gone is counted in `result`, never silently left out.
    The `first` (files, bytes) are read however long they take; further files only within `max_seconds` of starting to read."""
    opened = used = 0
    deadline = None if max_seconds is None else time.monotonic() + max_seconds
    for path in files:
        rel = path.relative_to(folder).as_posix()
        try:
            size = path.stat().st_size
        except OSError:
            result.unreadable.append(rel)
            continue
        if size > MAX_FILE_BYTES:
            result.skipped.append(rel)
        elif (
            (max_files is not None and opened >= max_files)
            or (max_bytes is not None and used + size > max_bytes)
            or (deadline is not None and (opened >= first[0] or used + size > first[1]) and time.monotonic() > deadline)
        ):
            result.over_bound += 1
        else:
            opened, used = opened + 1, used + size
            yield path, rel


def search(  # noqa: PLR0913 - one keyword per bound of a look
    folder: Path,
    query: str,
    *,
    prefer: list[str] | None = None,
    max_files: int | None = None,
    max_bytes: int | None = None,
    max_entries: int | None = None,
    max_seconds: float | None = None,
    first: tuple[int, int] = (0, 0),
) -> Result:
    """Lines matching the query (atlas_query syntax: words, OR, groups, -exclude, "phrases", prefix*). Whole words."""
    if not query.strip():
        return Result("refused", reason="Type a word to search for.")
    if len(query) > MAX_QUERY_CHARS:
        return Result("refused", reason=f"The search is longer than {MAX_QUERY_CHARS} characters. Shorten it.")
    try:
        test = compile_query(query)
    except QueryError as error:
        return Result("refused", reason=str(error))
    result = Result("no_results")
    files, result.unsupported, cut = _list(folder, max_entries, result.unlisted)
    if cut and max_entries is not None:
        result.listing_limit = max_entries
    if prefer is not None:
        files = _ranked(files, prefer)
    for path, rel in _within_bounds(folder, files, result, max_files, max_bytes, max_seconds, first):
        read = _text_units(path)
        if read is None:
            result.unreadable.append(rel)
            continue
        units, complete = read
        if not complete:  # some pages have no text layer: the file is searched as far as it can be, and the search says so
            result.unreadable.append(rel)
        else:
            result.read += 1
        for number, line, kind in units:
            if test(line):
                result.hits.append(Hit(rel, number, line, kind))
    return _finish(result)


def _finish(result: Result) -> Result:
    """Set the state: a search that left files unread or unlisted is never reported as a complete search."""
    if result.unreadable or result.skipped or result.over_bound or result.listing_limit or result.unlisted:
        result.state = "partial" if result.hits else "partial_no_results"
        result.notice = _notice(result.skipped, result.unreadable, result.over_bound, result.listing_limit, result.unlisted)
    elif result.hits:
        result.state = "results"
    return result


def _notice(skipped: list[str], unreadable: list[str], over_bound: int = 0, listing_limit: int = 0, unlisted: list[str] | None = None) -> str:
    parts = []
    if unlisted:
        parts.append(f"{len(unlisted)} folder(s) could not be listed, so their files were not looked at: {', '.join(unlisted)}. These results are partial.")
    if listing_limit:
        parts.append(f"The listing of the folder stopped after {listing_limit} files and folders. The rest were not looked at, so these results are partial.")
    if over_bound:
        parts.append(f"{over_bound} file(s) were not read: this look reached its limit of files, bytes or time.")
    if skipped:
        parts.append(f"{len(skipped)} file(s) over the size limit were not searched: {', '.join(skipped)}.")
    if unreadable:
        parts.append(f"{len(unreadable)} file(s) could not be read and were not searched: {', '.join(unreadable)}.")
    return " ".join(parts)
