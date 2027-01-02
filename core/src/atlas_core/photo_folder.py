"""Reads the owner's photos folder into `photos` records and, for each photo, every detail the file holds: the file's own facts
(name, folder, size, times), the image's facts (size, format, colour mode, frames) and all of its EXIF tags (camera, lens, exposure,
date taken, GPS). Pixels are not read for search; a photo's content (what is in it, its text) is not part of this reader (PHO-04).

The time is the file's modification time, in UTC. A folder entry that is not a photo or video, is a link, or cannot be read is skipped.
Videos get the file's own facts only: no video metadata parser is built here.
"""

import hashlib
import os
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .records import Record, RecordError

try:  # EXIF needs Pillow; without it the photo still indexes with its file facts only
    from PIL import ExifTags, Image, UnidentifiedImageError
except ImportError:  # pragma: no cover - Pillow is a declared dependency
    Image = None
    ExifTags = None
    UnidentifiedImageError = OSError

try:  # HEIC and HEIF (the iPhone format) are opened through pillow-heif
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover - pillow-heif is a declared dependency
    pass

DOMAIN = "photos"
PHOTO_SUFFIXES = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".jpe",
        ".jfif",
        ".png",
        ".heic",
        ".heif",
        ".avif",
        ".gif",
        ".tif",
        ".tiff",
        ".webp",
        ".bmp",  # opened, EXIF read
        ".dng",
        ".cr2",
        ".cr3",
        ".nef",
        ".arw",
        ".raf",
        ".orf",
        ".rw2",  # camera raw: file facts and any EXIF Pillow can reach
    }
)
VIDEO_SUFFIXES = frozenset({".mov", ".mp4", ".m4v"})
MAX_FILES = 500_000  # a bound on one read; the timeline reports when it is cut (PRD-Q09)
MAX_DETAILS = 200  # per photo: every EXIF tag up to this many, then the rest are left out
MAX_VALUE_CHARS = 200
MAX_LATITUDE = 90.0
MAX_LONGITUDE = 180.0
GPS_ALTITUDE = 6  # the EXIF GPS tag for altitude
_NAME = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Entry:
    """A photo folder entry: its record, its path and its path relative to the folder."""

    record: Record
    path: Path
    relative: str
    stat_key: str  # size and modified time in nanoseconds: a change here means the details are read again


def _kind(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in PHOTO_SUFFIXES:
        return "photo"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return None


EXIF_DATE_ORIGINAL = 0x9003  # in the Exif block (0x8769)
EXIF_IFD = 0x8769
EXIF_DATE_FORMAT = "%Y:%m:%d %H:%M:%S"


def _capture_time(path: Path) -> str | None:
    """The EXIF capture date (DateTimeOriginal) as UTC ISO text, or None when the photo holds none this reader can read."""
    if Image is None:
        return None
    try:
        with Image.open(path) as image:
            raw = image.getexif().get_ifd(EXIF_IFD).get(EXIF_DATE_ORIGINAL)
        if not raw:
            return None
        taken = datetime.strptime(str(raw).strip(), EXIF_DATE_FORMAT).replace(tzinfo=UTC)
    except (OSError, SyntaxError, UnidentifiedImageError, ValueError):
        return None
    return taken.replace(microsecond=0).isoformat() if taken <= datetime.now(UTC) else None


def _passed_over(name: str, top: bool) -> bool:
    """A folder that is not part of the library: hidden ones (Atlas's photo trash too), a disk image such as a Mac backup, and, at the top,
    what an earlier Atlas photo index keeps beside the photos (its previews and face crops are not photos)."""
    return name.startswith(".") or name.endswith(".sparsebundle") or (top and name == "Aperture")


def _candidates(folder: Path) -> Iterator[tuple[Path, str, str]]:
    """Each photo or video file under `folder` in sorted order, as (path, relative path, kind). Only names are looked at here: no file is opened or stat-ed."""
    found = []
    for place, folders, files in os.walk(folder):
        here = Path(place)
        folders[:] = [name for name in folders if not _passed_over(name, here == folder)]  # pruned: a backup's thousands of parts are never walked
        found += [path for name in files if not name.startswith(".") and _kind(path := here / name) is not None]
    for path in sorted(found):
        if not path.is_symlink() and path.is_file():
            yield path, path.relative_to(folder).as_posix(), str(_kind(path))


def _record_id(relative: str) -> str:
    return "ph" + hashlib.sha256(relative.encode()).hexdigest()[:40]


def _entry(path: Path, relative: str, kind: str, known: Mapping[str, tuple[str, str]] = MappingProxyType({})) -> Entry | None:
    """The metadata entry of one file, or None when it cannot be read (the file is then skipped). A file that is as it was when it was last read
    (`known`: record id -> its state and its date) is not opened again."""
    try:
        st = path.stat()
        file_time = datetime.fromtimestamp(st.st_mtime, UTC).replace(microsecond=0).isoformat()
        state = f"{st.st_size}:{st.st_mtime_ns}"
        before = known.get(_record_id(relative))
        if before is not None and before[0] == state:
            capture = before[1] if before[1] != file_time else None
        else:
            capture = _capture_time(path) if kind == "photo" else None
        stamp = capture or file_time  # PHO-02: the capture date when the photo holds one
        date_source = "exif" if capture else "file_modified"  # PHO-02: which source gave the date, never guessed
        record = Record(_record_id(relative), DOMAIN, stamp, path.name[:120], {"kind": kind, "taken": stamp, "date_source": date_source})
        return Entry(record, path, relative, state)
    except (OSError, RecordError, ValueError):
        return None


def read_entries(folder: Path, known: Mapping[str, tuple[str, str]] = MappingProxyType({})) -> list[Entry]:
    """Every photo and video directly or indirectly in `folder`, up to MAX_FILES, with the path needed to read its details."""
    entries: list[Entry] = []
    if not folder.is_dir():
        return entries
    for path, relative, kind in _candidates(folder):
        if len(entries) >= MAX_FILES:
            break
        entry = _entry(path, relative, kind, known)
        if entry is not None:
            entries.append(entry)
    return entries


def find_entry(folder: Path, wanted: Callable[[str], bool]) -> Entry | None:
    """The one entry whose record id satisfies `wanted`, or None. Only the names are walked; the EXIF and stat reads happen for that file alone
    (the same entry `read_entries` would give for it; the MAX_FILES bound applies to the walk as it does there)."""
    if not folder.is_dir():
        return None
    for count, (path, relative, kind) in enumerate(_candidates(folder), start=1):
        if count > MAX_FILES:
            break
        if wanted(_record_id(relative)):
            return _entry(path, relative, kind)
    return None


def read_folder(folder: Path) -> list[Record]:
    """Metadata records for every photo and video in `folder` (the timeline's view: kind and time)."""
    return [entry.record for entry in read_entries(folder)]


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        value = value.rstrip(b"\x00").decode("utf-8")  # raises on binary blobs such as MakerNote: the caller skips the tag
    return str(value).strip()[:MAX_VALUE_CHARS]


def _key(name: str) -> str:
    return _NAME.sub("_", name.lower()).strip("_") or "tag"


def _content_sha256(path: Path) -> str:
    """The digest of the file's bytes (UC-057: a stored file is the photo only while its bytes are these), or "" when it cannot be read."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while block := handle.read(1 << 20):
                digest.update(block)
    except OSError:
        return ""
    return digest.hexdigest()


def file_details(path: Path, kind: str, relative: str) -> dict[str, str]:
    """Every detail the file holds, as text. Never raises: a file that cannot be read gives the facts it can."""
    details: dict[str, str] = {}
    try:
        st = path.stat()
        parent = Path(relative).parent.as_posix()
        details.update(
            {
                "file_name": path.name[:255],
                "folder_path": "" if parent == "." else parent[:255],
                "extension": path.suffix.lower(),
                "size_bytes": str(st.st_size),
                "modified": datetime.fromtimestamp(st.st_mtime, UTC).replace(microsecond=0).isoformat(),
                "accessed": datetime.fromtimestamp(st.st_atime, UTC).replace(microsecond=0).isoformat(),
                "status_changed": datetime.fromtimestamp(st.st_ctime, UTC).replace(microsecond=0).isoformat(),
            }
        )
        birth = getattr(st, "st_birthtime", None)
        if birth is not None:
            details["created"] = datetime.fromtimestamp(birth, UTC).replace(microsecond=0).isoformat()
    except OSError:
        return details
    digest = _content_sha256(path)
    if digest:
        details["content_sha256"] = digest
    if kind == "photo" and Image is not None:
        details.update(_image_details(path))
    return details


def _degrees(parts: Any, ref: Any) -> float | None:
    """Degrees, minutes and seconds (as EXIF stores them) to decimal degrees; south and west are negative."""
    try:
        degrees, minutes, seconds = (float(v) for v in parts)
    except (TypeError, ValueError):
        return None
    value = degrees + minutes / 60 + seconds / 3600
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", "ignore")
    return -value if str(ref).strip().upper() in ("S", "W") else value


def _location(gps: dict[int, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    lat = _degrees(gps.get(2, ()), gps.get(1))
    lon = _degrees(gps.get(4, ()), gps.get(3))
    if lat is not None and lon is not None and abs(lat) <= MAX_LATITUDE and abs(lon) <= MAX_LONGITUDE:
        found["latitude"] = f"{lat:.6f}"
        found["longitude"] = f"{lon:.6f}"
    if GPS_ALTITUDE in gps:
        try:
            altitude = float(gps[GPS_ALTITUDE])
            below_sea = gps.get(5) in (1, b"\x01")
            found["altitude_m"] = f"{-altitude if below_sea else altitude:.1f}"
        except (TypeError, ValueError):
            pass
    return found


def _image_details(path: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        with Image.open(path) as image:
            found["width"] = str(image.width)
            found["height"] = str(image.height)
            found["image_format"] = image.format or ""
            found["color_mode"] = image.mode
            found["frames"] = str(getattr(image, "n_frames", 1))
            exif = image.getexif()
            blocks = [("tiff_", exif, ExifTags.TAGS), ("exif_", exif.get_ifd(0x8769), ExifTags.TAGS), ("gps_", exif.get_ifd(0x8825), ExifTags.GPSTAGS)]
            found.update(_location(dict(exif.get_ifd(0x8825))))
            for prefix, tags, names in blocks:
                for tag, value in tags.items():
                    if len(found) >= MAX_DETAILS:
                        return found
                    try:
                        text = _text(value)
                    except (UnicodeDecodeError, ValueError):
                        continue
                    name = prefix + _key(str(names.get(tag, f"tag_{tag}")))
                    if text and name not in found:
                        found[name] = text
    except (OSError, SyntaxError, UnidentifiedImageError, ValueError):
        return found  # not an image Pillow can open (for example HEIC without a plug-in): the file facts remain
    return found


class FolderPhotos:
    """A photos folder as a read-only source: the timeline asks for its metadata snapshot."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def metadata_snapshot(self) -> list[Record]:
        """Return the metadata records read from the photo folder."""
        return read_folder(self._folder)
