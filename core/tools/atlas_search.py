"""Direct search of a folder of text files. No index, no cache: each search reads the files (requirements: docs/WEB_SEARCH_REQUIREMENTS.md)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED = (".txt", ".md")
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_QUERY_CHARS = 300


@dataclass
class Hit:
    file: str
    line: int
    excerpt: str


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
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            result.unreadable.append(rel)
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            folded = line.casefold()
            if all(word in folded for word in words):
                result.hits.append(Hit(rel, number, line))
    if result.hits:
        result.state = "results"
    if result.unreadable or result.skipped:
        result.state = "partial" if result.hits else "no_results"
    return result
