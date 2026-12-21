"""Reads the owner's photos folder into `photos` records (metadata only: kind and time). Nothing about a photo's content is read.

The time is the file's modification time, in UTC. A folder entry that is not a photo or video, is a link, or cannot be read is skipped.
This reader is not yet wired into the Core's source table or consent (see docs/genesis/DECISIONS.md, photos).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from .records import Record, RecordError

DOMAIN = "photos"
PHOTO_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".tif", ".tiff", ".webp"})
VIDEO_SUFFIXES = frozenset({".mov", ".mp4", ".m4v"})
MAX_FILES = 50_000  # a bound on one read; the timeline reports when it is cut (PRD-Q09)


def _kind(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in PHOTO_SUFFIXES:
        return "photo"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return None


def read_folder(folder: Path) -> list[Record]:
    """Metadata records for every photo and video directly or indirectly in `folder`, up to MAX_FILES."""
    records: list[Record] = []
    if not folder.is_dir():
        return records
    for path in sorted(folder.rglob("*")):
        if len(records) >= MAX_FILES:
            break
        if path.is_symlink() or not path.is_file():
            continue
        kind = _kind(path)
        if kind is None:
            continue
        try:
            stamp = datetime.fromtimestamp(path.stat().st_mtime, UTC).replace(microsecond=0).isoformat()
            relative = path.relative_to(folder).as_posix()
            record_id = "ph" + hashlib.sha256(relative.encode()).hexdigest()[:40]
            records.append(Record(record_id, DOMAIN, stamp, path.name[:120], {"kind": kind, "taken": stamp}))
        except (OSError, RecordError, ValueError):
            continue
    return records


class FolderPhotos:
    """A photos folder as a read-only source: the timeline asks for its metadata snapshot."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def metadata_snapshot(self) -> list[Record]:
        return read_folder(self._folder)
