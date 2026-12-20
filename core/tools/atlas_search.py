"""Direct search of a folder of text files. No index, no cache: each search reads the files (requirements: docs/WEB_SEARCH_REQUIREMENTS.md)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED = (".txt", ".md", ".pdf")
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_QUERY_CHARS = 300


@dataclass
class Hit:
    file: str
    line: int  # line number in a text file; page number in a PDF (see `where`)
    excerpt: str
    where: str = "line"  # "line" or "page"


@dataclass
class Result:
    state: str  # "results" | "no_results" | "partial" | "refused"
    hits: list[Hit] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _files(folder: Path) -> list[Path]:
    found = []
    for root, dirs, names in os.walk(folder, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(root) / name
            if name.startswith(".") or path.suffix.lower() not in ALLOWED or path.is_symlink():
                continue
            found.append(path)
    return sorted(found, key=lambda p: p.relative_to(folder).as_posix())


def _pdf_pages(path: Path) -> list[str]:
    """Text of each page that has a text layer. A PDF with no text layer (a scan) yields no pages and is reported as unreadable."""
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValueError("encrypted")
    return [page.extract_text() or "" for page in reader.pages]


def _text_units(path: Path) -> list[tuple[int, str, str]] | None:
    """(number, line, kind) for every line of a readable file, or None if it cannot be read as text."""
    if path.suffix.lower() == ".pdf":
        try:
            pages = _pdf_pages(path)
        except Exception:  # noqa: BLE001  (an unreadable PDF is reported, never guessed)
            return None
        if not any(p.strip() for p in pages):
            return None  # no text layer: a scan is not searched
        return [(n, line, "page") for n, page in enumerate(pages, start=1) for line in page.splitlines()]
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None
    return [(n, line, "line") for n, line in enumerate(text.splitlines(), start=1)]


def search(folder: Path, query: str) -> Result:
    words = query.casefold().split()
    if not words or len(query) > MAX_QUERY_CHARS:
        return Result("refused")
    result = Result("no_results")
    for path in _files(folder):
        rel = path.relative_to(folder).as_posix()
        if path.stat().st_size > MAX_FILE_BYTES:
            result.skipped.append(rel)
            continue
        units = _text_units(path)
        if units is None:
            result.unreadable.append(rel)
            continue
        for number, line, kind in units:
            if all(word in line.casefold() for word in words):
                result.hits.append(Hit(rel, number, line, kind))
    if result.hits:
        result.state = "results"
    if result.unreadable or result.skipped:
        result.state = "partial" if result.hits else "no_results"
    return result
