"""Photos in a folder, for the local website: list and search by name, date and kind. No picture content is read or searched
(that needs a model). The date is the EXIF capture date when present, else the file's modification date. Nothing is stored.

Requirements (this module): supported files .jpg .jpeg .png .gif .webp; hidden files and symlinks ignored; files over 50 MB skipped and reported;
a file that cannot be opened as an image is reported as unreadable; results are ordered newest first, then by name.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError

ALLOWED = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_PHOTO_BYTES = 50 * 1024 * 1024
MAX_QUERY_CHARS = 300
EXIF_DATE_TAG = 36867  # DateTimeOriginal
EXIF_FORMAT = "%Y:%m:%d %H:%M:%S"


@dataclass
class Photo:
    file: str
    taken: str  # ISO date, from EXIF when present
    source: str  # "exif" or "file"
    kind: str  # file type, e.g. "jpeg"
    size_bytes: int


@dataclass
class PhotoResult:
    state: str  # "results" | "no_results" | "partial" | "refused"
    photos: list[Photo]
    unreadable: list[str]
    skipped: list[str]


def _files(folder: Path) -> list[Path]:
    found = []
    for path in folder.rglob("*"):
        if any(part.startswith(".") for part in path.relative_to(folder).parts) or path.is_symlink() or not path.is_file():
            continue
        if path.suffix.lower() in ALLOWED:
            found.append(path)
    return sorted(found, key=lambda p: p.relative_to(folder).as_posix())


def _taken(path: Path) -> tuple[str, str, str]:
    """(ISO date, source, kind). Raises if the file is not a readable image."""
    with Image.open(path) as image:
        image.verify()
    with Image.open(path) as image:
        kind = (image.format or "unknown").lower()
        raw = image.getexif().get(EXIF_DATE_TAG)
    if raw:
        try:
            return datetime.strptime(str(raw), EXIF_FORMAT).replace(tzinfo=UTC).isoformat(timespec="seconds"), "exif", kind
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds"), "file", kind


def search(folder: Path, query: str = "", since: str = "", until: str = "", kind: str = "") -> PhotoResult:
    """Photos whose name contains every word of `query`, dated between `since` and `until` (ISO dates, inclusive), of file type `kind`."""
    words = query.casefold().split()
    if len(query) > MAX_QUERY_CHARS:
        return PhotoResult("refused", [], [], [])
    result = PhotoResult("no_results", [], [], [])
    for path in _files(folder):
        rel = path.relative_to(folder).as_posix()
        if path.stat().st_size > MAX_PHOTO_BYTES:
            result.skipped.append(rel)
            continue
        try:
            taken, source, file_kind = _taken(path)
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
            result.unreadable.append(rel)
            continue
        if words and not all(w in rel.casefold() for w in words):
            continue
        if (since and taken[:10] < since) or (until and taken[:10] > until) or (kind and file_kind != kind.casefold()):
            continue
        result.photos.append(Photo(rel, taken, source, file_kind, path.stat().st_size))
    result.photos.sort(key=lambda p: (p.taken, p.file), reverse=True)
    if result.photos:
        result.state = "results"
    if result.unreadable or result.skipped:
        result.state = "partial" if result.photos else "no_results"
    return result
