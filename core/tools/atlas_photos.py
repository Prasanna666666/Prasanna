"""Photos in a folder, for the local website: list and search by name, date and kind. No picture content is read or searched
(that needs a model). The date is the EXIF capture date when present, else the file's modification date. `search` stores nothing.

The photo manager (UC-026) starts from the saved catalogue (`catalogued`): one sealed row per file, reused while the file's size and time are
unchanged, so only new and changed files are read. A move, copy, rename or trash is reviewed first, never replaces a file, is recorded on the
photos drive itself, updates the catalogue, and can be undone after a restart. Nothing is ever deleted.

Requirements (this module): supported files .jpg .jpeg .png .gif .webp; hidden files and symlinks ignored; files over 50 MB skipped and reported;
a file that cannot be opened as an image is reported as unreadable; results are ordered newest first, then by name.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import html
import io
import os
import secrets
import shutil
import stat as stat_module
import subprocess  # nosec B404 - the Mac's own picture converter only
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote, urlencode

import atlas_cache_box as cache_box  # SEC-06: sealed cache
import atlas_photo_legacy
from atlas_query import matches, parse
from PIL import Image, ImageOps, UnidentifiedImageError

from atlas_core.photo_look import SIDE, blurred

try:  # HEIC, the iPhone format: Pillow's optional reader where it is installed, else the Mac's own converter (open_picture)
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIC_READER = True
except ImportError:
    HEIC_READER = False
HEIC = frozenset({".heic", ".heif"})
SIPS = "/usr/bin/sips"  # part of macOS
ALLOWED = {".jpg", ".jpeg", ".png", ".gif", ".webp"} | (HEIC if HEIC_READER or sys.platform == "darwin" else frozenset())
MAX_PHOTO_BYTES = 50 * 1024 * 1024
VIDEO_TYPES = {".mov": "video/quicktime", ".mp4": "video/mp4", ".m4v": "video/mp4"}
EXIF_IFD = 0x8769
EXIF_DATE_TAG = 36867  # DateTimeOriginal
ORIENTATION = 0x0112  # the EXIF tag that says which way up a photo is
EXIF_FORMAT = "%Y:%m:%d %H:%M:%S"
UNREADABLE = (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError)


@functools.lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


def _ocr_lines(path: Path) -> list[str]:
    """The text lines written inside a picture (RapidOCR, models bundled in the package). Nothing is stored."""
    found, _ = _engine()(str(path))
    return [row[1] for row in (found or [])]


_OCR_TURN = threading.Lock()  # one picture at a time: the recogniser is shared


def ocr_words(data: bytes) -> list[tuple[str, float]]:
    """The lines written in one picture given as bytes, each with the recogniser's confidence (0 to 1). Nothing is stored."""
    with _OCR_TURN:
        found, _ = _engine()(data)
    return [(str(row[1]), float(row[2])) for row in (found or []) if str(row[1]).strip()]


GPS_IFD = 0x8825
GPS_LAT, GPS_LAT_REF, GPS_LON, GPS_LON_REF = 2, 1, 4, 3  # EXIF GPS tag numbers
MAX_LAT, MAX_LON = 90, 180
MIN_CITY_POPULATION = 1000


def _dms(value, ref) -> float | None:
    """Degrees, minutes, seconds (EXIF rationals) with a hemisphere letter, to signed decimal degrees."""
    try:
        degrees = sum(float(part) / (60**i) for i, part in enumerate(value))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return -degrees if str(ref).upper() in ("S", "W") else degrees


def _gps(path: Path) -> tuple[float, float] | None:
    """The GPS position stored in the photo's EXIF data, if any."""
    with open_picture(path) as image:
        gps = image.getexif().get_ifd(GPS_IFD)
    if not gps or GPS_LAT not in gps or GPS_LON not in gps:
        return None
    lat, lon = _dms(gps[GPS_LAT], gps.get(GPS_LAT_REF)), _dms(gps[GPS_LON], gps.get(GPS_LON_REF))
    if lat is None or lon is None or not (-MAX_LAT <= lat <= MAX_LAT and -MAX_LON <= lon <= MAX_LON):
        return None
    return lat, lon


@functools.lru_cache(maxsize=1)
def _cities():
    import numpy as np
    from geonamescache import GeonamesCache

    cities = [c for c in GeonamesCache().get_cities().values() if c["population"] >= MIN_CITY_POPULATION]
    names = [f"{c['name']}, {c['countrycode']}" for c in cities]
    coords = np.radians(np.asarray([[c["latitude"], c["longitude"]] for c in cities]))
    return names, coords


@functools.lru_cache(maxsize=256)
def place_coordinates(name: str) -> tuple[float, float] | None:
    """Where a named city is, from the same bundled offline list (the largest city of that name); None when the list does not hold it."""
    from geonamescache import GeonamesCache

    wanted = name.split(",", maxsplit=1)[0].strip().casefold()
    found = [
        c for c in GeonamesCache().get_cities().values() if wanted and (c["name"].casefold() == wanted or wanted in (a.casefold() for a in c["alternatenames"]))
    ]
    best = max(found, key=lambda c: (c["name"].casefold() == wanted, c["population"]), default=None)
    return None if best is None else (float(best["latitude"]), float(best["longitude"]))


def place_name(lat: float, lon: float) -> str:
    """The nearest city with population of at least 1,000 (offline, from the bundled city list). Approximate, not an address."""
    import numpy as np

    names, coords = _cities()
    target = np.radians([lat, lon])
    a = np.sin((coords[:, 0] - target[0]) / 2) ** 2 + np.cos(target[0]) * np.cos(coords[:, 0]) * np.sin((coords[:, 1] - target[1]) / 2) ** 2
    return names[int(np.argmin(a))]


@dataclass
class Photo:
    """A photo in the library: its file, date taken and where that date came from."""

    file: str
    taken: str  # ISO date, from EXIF when present
    source: str  # "exif" or "file"
    kind: str  # file type, e.g. "jpeg"
    size_bytes: int
    album: str  # the folder the photo is in ("" for the top folder)
    place: str  # nearest city from the GPS position in the photo ("" if none)
    digest: str  # SHA-256 of the bytes: equal digests are duplicates
    width: int = 0  # filled by the catalogue; 0 = not measured
    height: int = 0
    look: str = ""  # the picture's shape and colours in short, for finding look-alikes (see _look)
    blurred: bool = False
    lat: float | None = None  # only measured GPS
    lon: float | None = None


@dataclass
class Video:
    """A video in the library, known by name and file time only: its bytes are read when the owner plays it, never to list it."""

    file: str
    taken: str  # ISO time of the file's last change


@dataclass
class PhotoResult:
    """The outcome of a photo search: its state, matching photos and unreadable files."""

    state: str  # "results" | "no_results" | "partial" | "refused"
    photos: list[Photo]
    unreadable: list[str]
    skipped: list[str]
    waiting: int = 0  # photos in the folder that are not in the catalogue yet
    cancelled: bool = False  # the reading was stopped before every new photo was read (what was read is kept)
    coverage_complete: bool = True  # all directory entries visited, not a bounded/cancelled sample
    checked_entries: int = 0
    saved_only: int = 0  # previously stored metadata not rechecked this visit
    catalogue_notice: str = ""
    legacy_more: bool = False
    videos: list[Video] = field(default_factory=list)  # newest first


def _files(folder: Path) -> list[Path]:
    found = []
    for path in folder.rglob("*"):
        if any(part.startswith(".") for part in path.relative_to(folder).parts) or path.is_symlink() or not path.is_file():
            continue
        if path.suffix.lower() in ALLOWED:
            found.append(path)
    return sorted(found, key=lambda p: p.relative_to(folder).as_posix())


@functools.lru_cache(maxsize=2)  # one photo is opened several times in a row: its date, its place, its size
def _converted(path: str, _stamp: tuple[int, int]) -> bytes:
    """A HEIC photo as JPEG with its metadata, made by the Mac's own converter in a private temporary folder. The original is only read."""
    with tempfile.TemporaryDirectory(prefix="atlas-heic-") as place:
        target = Path(place) / "photo.jpg"
        done = subprocess.run([SIPS, "-s", "format", "jpeg", path, "--out", str(target)], capture_output=True, timeout=60, check=False)  # noqa: S603 - fixed tool, an absolute path from the folder walk  # nosec B603
        if done.returncode != 0 or not target.is_file():
            raise UnidentifiedImageError("heic")
        return target.read_bytes()


def open_picture(path: Path) -> Image.Image:
    """The picture in a file, HEIC included."""
    if path.suffix.lower() not in HEIC or HEIC_READER:
        return Image.open(path)
    stat = path.stat()
    try:
        return Image.open(io.BytesIO(_converted(str(path.absolute()), (stat.st_size, stat.st_mtime_ns))))
    except subprocess.TimeoutExpired:
        raise UnidentifiedImageError("heic") from None


def _taken(path: Path) -> tuple[str, str, str]:
    """(ISO date, source, kind). Raises if the file is not a readable image."""
    with open_picture(path) as image:
        image.verify()
    with open_picture(path) as image:
        kind = (image.format or "unknown").lower()
        exif = image.getexif()
        raw = exif.get_ifd(EXIF_IFD).get(EXIF_DATE_TAG) or exif.get(EXIF_DATE_TAG)  # cameras keep it in the Exif part
    if raw:
        try:
            return datetime.strptime(str(raw), EXIF_FORMAT).replace(tzinfo=UTC).isoformat(timespec="seconds"), "exif", kind
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds"), "file", kind


def search(folder: Path, query: str = "", since: str = "", until: str = "", kind: str = "", place_query: str = "") -> PhotoResult:
    """Photos whose name contains every word of `query`, dated between `since` and `until` (ISO dates, inclusive), of file type `kind`."""
    if query.strip():
        parse(query)  # raises QueryError with the reason for a malformed search
    result = PhotoResult("no_results", [], [], [])
    for path in _files(folder):
        rel = path.relative_to(folder).as_posix()
        if path.stat().st_size > MAX_PHOTO_BYTES:
            result.skipped.append(rel)
            continue
        try:
            taken, source, file_kind = _taken(path)
        except UNREADABLE:
            result.unreadable.append(rel)
            continue
        if query and not matches(query, rel):
            continue
        if (since and taken[:10] < since) or (until and taken[:10] > until) or (kind and file_kind != kind.casefold()):
            continue
        album = str(Path(rel).parent) if Path(rel).parent != Path(".") else ""
        position = _gps(path)
        place = place_name(*position) if position else ""
        if place_query and not matches(place_query, place):
            continue
        result.photos.append(Photo(rel, taken, source, file_kind, path.stat().st_size, album, place, hashlib.sha256(path.read_bytes()).hexdigest()))
    result.photos.sort(key=lambda p: (p.taken, p.file), reverse=True)
    if result.photos:
        result.state = "results"
    if result.unreadable or result.skipped:
        result.state = "partial" if result.photos else "no_results"
    return result


def albums(photos: list[Photo]) -> dict[str, list[Photo]]:
    """Photos grouped by folder, folder names sorted; the top folder is shown as "" (no album)."""
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(photo.album, []).append(photo)
    return dict(sorted(grouped.items()))


def duplicates(photos: list[Photo]) -> list[list[str]]:
    """Groups of files with identical bytes (two or more files)."""
    by_digest: dict[str, list[str]] = {}
    for photo in photos:
        by_digest.setdefault(photo.digest, []).append(photo.file)
    return [sorted(files) for files in by_digest.values() if len(files) > 1]


NEAR_POINTS = 64  # shape points compared between two photos
NEAR_DIFFERENT = 6  # look-alikes differ in at most this many
NEAR_COLOUR = 12  # and their colours by at most this much on average (of 255)


def _look(path: Path) -> str:
    """The picture in short: 64 bits (is each point of a 9 x 8 grey reduction brighter than its right neighbour) and a 4 x 4 colour reduction."""
    with open_picture(path) as image:
        image.draft("RGB", (256, 256))  # a JPEG is decoded small, which is much faster
        upright = ImageOps.exif_transpose(image).convert("RGB")
    grey = upright.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bits = "".join("1" if grey[row * 9 + col] > grey[row * 9 + col + 1] else "0" for row in range(8) for col in range(8))
    return f"{int(bits, 2):016x}" + upright.resize((4, 4), Image.Resampling.BOX).tobytes().hex()


def _soft(path: Path) -> bool:
    """Whether nothing in the photo is sharp (photo_look.blurred), judged on the same small copy the photo reader uses."""
    with open_picture(path) as image:
        image.draft("RGB", (SIDE, SIDE))
        grey = ImageOps.exif_transpose(image).convert("L")
    grey.thumbnail((SIDE, SIDE))
    return blurred(grey)


def _apart(one: Photo, other: Photo) -> int | None:
    """In how many of the 64 shape points two photos differ, or None when they do not look alike."""
    points = (int(one.look[:16], 16) ^ int(other.look[:16], 16)).bit_count()
    if points > NEAR_DIFFERENT:
        return None
    a, b = bytes.fromhex(one.look[16:]), bytes.fromhex(other.look[16:])
    return points if sum(abs(x - y) for x, y in zip(a, b, strict=True)) <= NEAR_COLOUR * len(a) else None


def near_duplicates(photos: list[Photo]) -> list[list[tuple[Photo, int]]]:
    """Groups of different files that look alike, the most detailed photo first, each with its distance to that one. A fixed calculation, no
    model. Each photo is compared with the group's first photo only, so a chain of small changes never joins unlike photos."""
    unique = {p.digest: p for p in reversed(photos) if p.look}
    ordered = sorted(unique.values(), key=lambda p: (-p.width * p.height, -p.size_bytes, p.file))
    buckets: dict[tuple[int, str], list[int]] = {}  # two values within 6 bits share at least 2 of their 8 bytes, so one shared byte finds them
    groups: list[list[tuple[Photo, int]]] = []
    for photo in ordered:
        keys = [(n, photo.look[n * 2 : n * 2 + 2]) for n in range(8)]
        found = sorted({number for key in keys for number in buckets.get(key, [])})
        near = min(((points, n) for n in found if (points := _apart(groups[n][0][0], photo)) is not None), default=None)
        if near is not None:
            groups[near[1]].append((photo, near[0]))
            continue
        groups.append([(photo, 0)])
        for key in keys:
            buckets.setdefault(key, []).append(len(groups) - 1)
    return [group for group in groups if len(group) > 1]


# ---- the catalogue: one saved row per file. The photos folder can be mounted anywhere: file names are relative to it. ----
CATALOGUE_FILE = "catalogue.json"
LEGACY_PROGRESS = "legacy-catalogue-progress.json"
CATALOGUE_VERSION = 1
SAVE_EVERY = 50  # rows are saved this often while photos are being read
SAVE_SHARE = 20  # and no sooner than this many times the last save's duration after it
NEW_PER_VIEW = 200  # opening the page reads at most this many new photos; the owner starts a scan for the rest
MAX_PAGE_DIGITS = 9
MIN_DUPLICATE_MEMBERS = 2
VIEW_ENTRY_LIMIT = 2000  # bound traversal before stat, including non-photo files
LOCKED_READ_LIMIT = 200  # with no key nothing can be saved, so every view or scan reads at most this many new photos (bounded, never all)
ROW_KEYS = frozenset({"size_bytes", "mtime", "taken", "source", "kind", "album", "place", "digest", "width", "height", "look", "blurred"})
_catalogue_lock = threading.RLock()


_rows_held: tuple[tuple, dict[str, dict]] | None = None  # the saved rows as last opened: opening them takes seconds for a large library


def _rows(folder: Path) -> dict[str, dict]:
    """The saved rows, whatever format wrote them: each row is checked on its own (see _usable), so a row an earlier format kept is reused."""
    global _rows_held  # noqa: PLW0603 - one held copy for the one photos folder
    if cache_box.locked():
        _rows_held = None
        return {}
    path = folder / CACHE_DIR / CATALOGUE_FILE
    try:
        info = path.stat()
    except OSError:
        return {}
    key = (path, info.st_mtime_ns, info.st_size, info.st_ino, cache_box.active())
    held = _rows_held
    if held is not None and held[0] == key:
        return dict(held[1])
    data = cache_box.load_json(path, "catalogue")  # SEC-06: sealed; empty without a key
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        return {}
    _rows_held = (key, data["files"])
    return dict(data["files"])


def _usable(row: object) -> bool:
    """A saved row is reused only with exactly the fields this version keeps; any other row is read again, within the same bound."""
    if not isinstance(row, dict):
        return False
    if row.get("unreadable") is True:
        return set(row) == {"size_bytes", "mtime", "unreadable"}
    return set(row) in (ROW_KEYS, ROW_KEYS | {"lat", "lon"})


def _save_rows(folder: Path, rows: dict[str, dict]) -> bool:
    try:
        cache_box.save_json(folder / CACHE_DIR / CATALOGUE_FILE, "catalogue", {"v": CATALOGUE_VERSION, "files": rows})
        return True
    except (cache_box.CacheLocked, OSError):
        return False


def _row(folder: Path, path: Path) -> dict:
    """Everything the catalogue keeps about one file; {"unreadable": True} when it is not a readable picture."""
    stat = path.stat()
    key = {"size_bytes": stat.st_size, "mtime": stat.st_mtime_ns}
    try:
        taken, source, kind = _taken(path)
        position = _gps(path)
        with open_picture(path) as image:
            width, height = ImageOps.exif_transpose(image).size if image.getexif().get(ORIENTATION, 1) != 1 else image.size
        look = _look(path)
        soft = _soft(path)
        digest = _sha(path)
    except UNREADABLE:
        return {**key, "unreadable": True}
    parent = path.relative_to(folder).parent
    found = Photo("", taken, source, kind, stat.st_size, "" if parent == Path(".") else parent.as_posix(), place_name(*position) if position else "", digest)
    row = {
        **asdict(found),
        "width": width,
        "height": height,
        "look": look,
        "blurred": soft,
        "lat": position[0] if position else None,
        "lon": position[1] if position else None,
        **key,
    }
    del row["file"]
    return row


def _walk_catalogue(folder: Path, result: PhotoResult, limit: int | None, stopped: Callable[[], bool], progress: Callable[[int], None]):
    """Visit entries lazily, check Stop before each next entry, never follow directory links."""
    directories = [folder]
    while directories:
        if stopped():
            result.cancelled, result.coverage_complete = True, False
            return
        directory = directories.pop()
        try:
            with os.scandir(directory) as entries:
                while True:
                    if stopped() or (limit is not None and result.checked_entries >= limit):
                        result.cancelled, result.coverage_complete = stopped(), False
                        return
                    entry = next(entries, None)
                    if entry is None:
                        break
                    result.checked_entries += 1
                    progress(result.checked_entries)
                    if entry.name.startswith(".") or entry.is_symlink() or (entry.name == "Aperture" and directory == folder):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        directories.append(Path(entry.path))
                    elif Path(entry.name).suffix.lower() in ALLOWED | VIDEO_TYPES.keys() and entry.is_file(follow_symlinks=False):
                        yield Path(entry.path), entry.stat(follow_symlinks=False)
        except OSError:
            result.coverage_complete = False  # unreadable directory, never prune unseen records


def _photos_from_rows(rows: dict[str, dict], result: PhotoResult) -> PhotoResult:
    for rel, row in rows.items():
        if not _usable(row) or rel.startswith(("/", ".")) or "/." in rel:  # plain text checks: a Path for every row takes long for a large library
            continue
        if row.get("unreadable"):
            result.unreadable.append(rel)
        else:
            result.photos.append(Photo(rel, **{k: v for k, v in row.items() if k != "mtime"}))
    result.photos.sort(key=lambda p: (p.taken, p.file), reverse=True)
    incomplete = result.unreadable or result.skipped or result.waiting or not result.coverage_complete or cache_box.locked()
    result.state = "partial" if incomplete else "results" if result.photos else "no_results"
    return result


VIDEOS_FILE = "videos.json"  # in CACHE_DIR, sealed: {relative path: file time in nanoseconds}
_videos_seen: dict[Path, dict[str, int]] = {}  # the last walk's list, so videos play when nothing can be saved (no key)


def _video_rows(folder: Path) -> dict[str, int]:
    data = None if cache_box.locked() else cache_box.load_json(folder / CACHE_DIR / VIDEOS_FILE, "videos")
    saved = data.get("files") if isinstance(data, dict) else None
    rows = saved if isinstance(saved, dict) else _videos_seen.get(folder, {})
    return {rel: when for rel, when in rows.items() if isinstance(when, int)}


def _keep_videos(folder: Path, walked: dict[str, int], complete: bool) -> dict[str, int]:
    """A partial walk never treats a video it did not reach as gone."""
    before = _video_rows(folder)
    rows = walked if complete else before | walked
    _videos_seen[folder] = rows
    if rows != before or not (folder / CACHE_DIR / VIDEOS_FILE).is_file():
        with contextlib.suppress(cache_box.CacheLocked, OSError):
            if rows or before:
                cache_box.save_json(folder / CACHE_DIR / VIDEOS_FILE, "videos", {"files": rows})
    return rows


def _videos(rows: dict[str, int]) -> list[Video]:
    newest = sorted(rows.items(), key=lambda item: (item[1], item[0]), reverse=True)
    return [Video(rel, datetime.fromtimestamp(when / 1e9, UTC).isoformat(timespec="seconds")) for rel, when in newest]


def open_video(folder: Path, relative: str) -> tuple[BinaryIO, int, str]:
    """(file, size, content type) of one listed video. Each step is opened without following links, so nothing outside the folder
    can be reached; a file that is not in the saved list, is hidden or is not a video is refused."""
    parts = relative.split("/")
    kind = VIDEO_TYPES.get(Path(relative).suffix.lower())
    if kind is None or relative not in _video_rows(folder) or parts[0] == "Aperture" or any(not p or p.startswith(".") for p in parts):
        raise ValueError("not a video in this folder")
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for number, part in enumerate(parts, start=1):
            flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_NONBLOCK if number == len(parts) else os.O_DIRECTORY)
            below = os.open(part, flags, dir_fd=handle)
            os.close(handle)
            handle = below
        info = os.fstat(handle)
        if not stat_module.S_ISREG(info.st_mode):
            raise ValueError("not a video in this folder")
    except BaseException:
        os.close(handle)
        raise
    return os.fdopen(handle, "rb"), info.st_size, kind


def saved_catalogue(folder: Path) -> PhotoResult:
    """Atomic saved rows only, so rendering progress never waits for a full traversal."""
    if not folder.is_dir():
        return PhotoResult("unavailable", [], [], [])
    saved = _rows(folder)
    videos = _videos(_video_rows(folder))
    return _photos_from_rows(saved, PhotoResult("partial", [], [], [], coverage_complete=False, saved_only=len(saved), videos=videos))


def _legacy_state(folder: Path) -> dict:
    if cache_box.locked():
        return {}
    state = cache_box.load_json(folder / CACHE_DIR / LEGACY_PROGRESS, "legacy-catalogue-progress")
    return state if isinstance(state, dict) else {}


def _legacy_cursor(folder: Path) -> tuple[str, int]:
    if cache_box.locked():
        raise WorkspaceError("Cache key unavailable; historical catalogue was not read.")
    stamp = atlas_photo_legacy.stamp(folder)
    state = _legacy_state(folder)
    if stamp is None:
        raise WorkspaceError("No supported historical catalogue is present in this selected folder.")
    if state and state.get("stamp") != stamp:
        raise WorkspaceError("Historical catalogue changed since the previous import. No additional saved rows were read.")
    after = state.get("next_id", 0)
    if after is None:
        raise WorkspaceError("The historical catalogue has no additional saved rows to import.")
    if type(after) is not int or after < 0:
        raise WorkspaceError("Historical progress could not be verified. No additional rows were read.")
    return stamp, after


def import_legacy(folder: Path, stopped: Callable[[], bool] = lambda: False) -> str:
    """One bounded historical page, explicitly continued by the owner; never reads original pixels."""
    with _catalogue_lock:
        try:
            stamp, after = _legacy_cursor(folder)
        except WorkspaceError as error:
            return str(error)
        inherited, notice, next_id = atlas_photo_legacy.read(folder, MAX_PHOTO_BYTES, stopped, after)
        if stamp != atlas_photo_legacy.stamp(folder):
            return "Historical catalogue changed during this read. No additional rows were saved."
        if not inherited and not notice.startswith("Historical Aperture catalogue version"):
            return notice or "Historical catalogue was unavailable."
        merged = inherited | _rows(folder)  # existing verified rows win over old metadata
        if not _save_rows(folder, merged):
            return "Saved catalogue is locked or read-only. Historical rows were not imported."
        try:
            cache_box.save_json(folder / CACHE_DIR / LEGACY_PROGRESS, "legacy-catalogue-progress", {"stamp": stamp, "next_id": next_id, "notice": notice})
        except (cache_box.CacheLocked, OSError):
            return notice + " Import progress could not be saved; retrying this page does not duplicate rows."
        return notice


def take_over_legacy(folder: Path, stopped: Callable[[], bool] = lambda: False) -> str:
    """Every page of the earlier index, read in the background and saved once. It reads that index only, never the photos, and changes nothing in it."""
    gathered: dict[str, dict] = {}
    try:
        stamp, after = _legacy_cursor(folder)
        while not stopped():
            rows, notice, next_id = atlas_photo_legacy.read(folder, MAX_PHOTO_BYTES, stopped, after)
            gathered |= rows
            if next_id is None or next_id <= after:
                break
            after = next_id
    except WorkspaceError as error:
        return str(error)
    if stopped() or not gathered or stamp != atlas_photo_legacy.stamp(folder):
        return ""
    with _catalogue_lock:
        if not _save_rows(folder, gathered | _rows(folder)):  # existing verified rows win over old metadata
            return ""
        with contextlib.suppress(cache_box.CacheLocked, OSError):
            cache_box.save_json(folder / CACHE_DIR / LEGACY_PROGRESS, "legacy-catalogue-progress", {"stamp": stamp, "next_id": None, "notice": notice})
    return notice


def legacy_has_more(folder: Path) -> bool:
    """Existing known import progress, not an inference that an arbitrary old index is usable."""
    state = _legacy_state(folder)
    return type(state.get("next_id")) is int


def _legacy_view(folder: Path, saved: dict, result: PhotoResult, stopped: Callable[[], bool], budget: int | None) -> tuple[dict, int | None]:
    if not (folder / "Aperture" / "data" / "aperture.db").is_file():
        return saved, budget
    if not cache_box.locked() and not stopped():
        if not saved and not _legacy_state(folder):
            result.catalogue_notice = import_legacy(folder, stopped)
            saved = _rows(folder)
        state = _legacy_state(folder)
        result.legacy_more = bool(state) and type(state.get("next_id")) is int  # rows of the old index are still to be taken over
        result.catalogue_notice = result.catalogue_notice or state.get("notice", "")
    if not cache_box.locked() and (
        budget is not None or result.legacy_more
    ):  # without the key nothing can be taken over: the bounded view shows the photos themselves
        budget = 0  # an old index is present; do not begin recomputing on opening its view
        if not result.catalogue_notice:
            result.catalogue_notice = "Historical catalogue present. Saved rows are used first; explicit scan is required for new or changed files."
    return saved, budget


def _collect_rows(
    folder: Path, result: PhotoResult, saved: dict, limit: int | None, stopped: Callable[[], bool], progress: Callable[[int], None]
) -> tuple[dict, list]:
    rows, fresh, visited, videos = {}, [], set(), {}
    for path, stat in _walk_catalogue(folder, result, limit, stopped, progress):
        rel = path.relative_to(folder).as_posix()
        if path.suffix.lower() in VIDEO_TYPES:  # listed from its name and file time; the file is not opened
            videos[rel] = stat.st_mtime_ns
            continue
        visited.add(rel)
        if stat.st_size > MAX_PHOTO_BYTES:
            result.skipped.append(rel)
        elif (row := saved.get(rel)) and _usable(row) and (row["size_bytes"], row["mtime"]) == (stat.st_size, stat.st_mtime_ns):
            rows[rel] = row
        else:
            fresh.append((stat.st_mtime_ns, rel, path))
    # A partial traversal never treats an unseen cached file as deleted.
    if not result.coverage_complete:
        retained = {rel: row for rel, row in saved.items() if rel not in visited}
        rows.update(retained)
        result.saved_only = len(retained)
    result.videos = _videos(_keep_videos(folder, videos, result.coverage_complete))
    fresh.sort(reverse=True)  # newest first, so the latest pictures are there first
    return rows, fresh


def catalogued(
    folder: Path,
    budget: int | None = NEW_PER_VIEW,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int], None] = lambda _: None,
    reading: Callable[[int, int], None] = lambda _done, _total: None,
    seconds: float | None = None,
) -> PhotoResult:
    """With `seconds`, new photos are read for at most that long: a page never waits for a slow drive. Reuse saved metadata first. View/locked traversal is bounded including non-photo entries; explicit scan is cancellable from its first entry."""
    stopped = cancel.is_set if cancel is not None else lambda: False
    with _catalogue_lock:
        if not folder.is_dir():
            return PhotoResult("unavailable", [], [], [])
        result = PhotoResult("no_results", [], [], [])
        saved, budget = _legacy_view(folder, _rows(folder), result, stopped, budget)
        limit = VIEW_ENTRY_LIMIT if budget is not None or cache_box.locked() else None
        rows, fresh = _collect_rows(folder, result, saved, limit, stopped, progress)
        if cache_box.locked():
            budget = LOCKED_READ_LIMIT if budget is None else min(budget, LOCKED_READ_LIMIT)
            result.catalogue_notice = "Cache key unavailable; this is a bounded unsaved view. Reconnect the key before a complete scan."
        read = 0
        selected = fresh if budget is None else fresh[:budget]
        reading(0, len(selected))
        until = None if seconds is None else time.monotonic() + seconds
        save_took, saved_at = 0.0, 0.0
        for _, rel, path in selected:
            if stopped():
                result.cancelled = True
                break
            if until is not None and time.monotonic() > until:
                break
            try:
                rows[rel] = _row(folder, path)
                read += 1
                reading(read, len(selected))
                # a long scan shows what it has read, and keeps it if it is stopped; saving a large catalogue takes at most a twentieth of the scan
                if read % SAVE_EVERY == 0 and time.monotonic() - saved_at >= SAVE_SHARE * save_took:
                    started = time.monotonic()
                    _save_rows(folder, rows if result.coverage_complete else saved | rows)
                    saved_at = time.monotonic()
                    save_took = saved_at - started
            except OSError:
                result.coverage_complete = False
        result.waiting = len(fresh) - read
        if rows != saved and not _save_rows(folder, rows):
            result.coverage_complete = False
            result.catalogue_notice += " Saved catalogue could not be written. This view may not survive restart."
        return _photos_from_rows(rows, result)


def _relocate(folder: Path, gone: set[str], new: dict[str, str]) -> None:
    """Update the saved catalogue after a change: rows of files that left go, and a file at a new place gets the row it already had (by its
    digest), or is read if there is none."""
    with _catalogue_lock:
        rows = _rows(folder)
        known = {row["digest"]: row for row in rows.values() if "digest" in row}
        for rel in gone:
            rows.pop(rel, None)
        for rel, digest in new.items():
            path = folder / rel
            if Path(rel).is_absolute() or not path.is_file():
                continue
            parent = Path(rel).parent
            stamp = {"mtime": path.stat().st_mtime_ns, "album": "" if parent == Path(".") else parent.as_posix()}
            rows[rel] = {**known[digest], **stamp} if digest in known else _row(folder, path)
        _save_rows(folder, rows)


def _walked_photo_path(folder: Path, relative: str) -> bool:
    """The same rules the folder walk applies: no hidden part, no link at any level, no top-level Aperture folder, a supported image."""
    parts = Path(relative).parts
    # The only hidden place shown is the owner's own trash review: exactly one file directly in TRASH_DIR.
    in_trash = Path(relative).parent == Path(TRASH_DIR)
    if not parts or Path(relative).is_absolute() or ".." in parts or parts[0] == "Aperture":
        return False
    if not in_trash and any(part.startswith(".") for part in parts):
        return False
    if Path(relative).suffix.lower() not in ALLOWED:
        return False
    current = folder
    for part in parts:  # checked as given, before any resolution: a link at any level is refused
        current = current / part
        if current.is_symlink():
            return False
    return current.is_file() and current.resolve().is_relative_to(folder.resolve())


THUMB_SIZE = 240
LARGE_SIZE = 1600  # the selected photo and the side-by-side comparison


def thumbnail(folder: Path, relative: str, size: int = THUMB_SIZE) -> bytes:
    """A JPEG, at most `size` pixels on a side and the right way up, of one photo inside the folder. Refuses anything outside the folder, links, and non-images."""
    if not _walked_photo_path(folder, relative):
        raise ValueError("not a photo in this folder")
    target = (folder / relative).resolve()
    with open_picture(target) as source:
        source.draft("RGB", (size * 2, size * 2))
        picture = ImageOps.exif_transpose(source).convert("RGB")
    picture.thumbnail((size, size))
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def _providers() -> list[str]:
    """On a Mac, use Apple's accelerators (Core ML: Neural Engine and GPU) when the ONNX runtime offers them; otherwise the CPU.
    Results must be the same either way: checked on the same photos before this is trusted on a Mac."""
    import sys

    import onnxruntime

    available = onnxruntime.get_available_providers()
    if sys.platform == "darwin" and "CoreMLExecutionProvider" in available:
        return ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


@functools.lru_cache(maxsize=1)
def _clip_image():
    from fastembed import ImageEmbedding

    return ImageEmbedding(model_name="Qdrant/clip-ViT-B-32-vision", providers=_providers())


@functools.lru_cache(maxsize=1)
def _clip_text():
    from fastembed import TextEmbedding

    return TextEmbedding(model_name="Qdrant/clip-ViT-B-32-text", providers=_providers())


def content_search(folder: Path, query: str, limit: int = 20, **filters) -> list[tuple[str, float]]:
    """Photos ranked by how closely a CLIP vision model matches their picture to the words (cosine similarity, highest first).
    These are ranked guesses, not exact matches. Each photo is read again on every search; nothing is stored."""
    import numpy as np

    photos = search(folder, **filters).photos
    if not photos or not query.strip():
        return []
    text_vector = np.asarray(next(iter(_clip_text().embed([query]))), dtype=float)
    images = [str(folder / p.file) for p in photos]
    picture_vectors = np.asarray(list(_clip_image().embed(images)), dtype=float)
    scores = picture_vectors @ text_vector / (np.linalg.norm(picture_vectors, axis=1) * np.linalg.norm(text_vector) + 1e-12)
    ranked = sorted(zip((p.file for p in photos), scores.tolist(), strict=True), key=lambda pair: pair[1], reverse=True)
    return [(name, round(score, 3)) for name, score in ranked[:limit]]


CACHE_DIR = ".atlas-cache"
CACHE_FILE = "photos.json"
CACHE_PARTS = "photos.part-*.json"


def _cache_path(folder: Path) -> Path:
    return folder / CACHE_DIR / CACHE_FILE


def load_cache(folder: Path) -> dict:
    """Saved per-photo data keyed by SHA-256: {"clip": [floats], "ocr": [lines]}. Sealed (SEC-06). Missing, locked or damaged = empty (rebuilt as needed)."""
    data = cache_box.load_json(_cache_path(folder), "photos")
    found = data if isinstance(data, dict) else {}
    for part in _cache_parts(folder):
        added = cache_box.load_json(part, "photos")
        for digest, value in (added if isinstance(added, dict) else {}).items():
            found.setdefault(digest, {}).update(value)
    return found


def _cache_parts(folder: Path) -> list[Path]:
    """The checkpoints written since the cache was last saved whole, oldest first."""
    return sorted((folder / CACHE_DIR).glob(CACHE_PARTS))


def add_to_cache(folder: Path, entries: dict) -> None:
    """Keep what was just read, sealed, in a file of its own. Rewriting the whole cache each time stopped every page for seconds on a large library."""
    try:
        cache_box.save_json(folder / CACHE_DIR / CACHE_PARTS.replace("*", f"{time.time_ns():020d}"), "photos", entries)
    except cache_box.CacheLocked:
        return


def cache_is_plain(folder: Path) -> bool:
    """True for a cache file from before SEC-06, which the next save must write sealed."""
    try:
        with _cache_path(folder).open("rb") as handle:
            return not handle.read(16).startswith(b'{"v": ')
    except OSError:
        return False


def save_cache(folder: Path, cache: dict, present: set[str]) -> None:
    """Write the cache sealed, keeping only photos that are still in the folder. With no key active nothing is written (fails closed; the photos are read again)."""
    kept = {digest: value for digest, value in cache.items() if digest in present}
    parts = _cache_parts(folder)  # listed before the write: what they hold is in `cache`
    try:
        cache_box.save_json(_cache_path(folder), "photos", kept)
    except cache_box.CacheLocked:
        return
    for part in parts:
        part.unlink(missing_ok=True)


def _clip_vectors(folder: Path, photos: list[Photo], cache: dict) -> dict[str, list[float]]:
    """CLIP vectors for photos not yet in the cache (computed in one batch). Returns the vector per digest."""
    missing = {}
    for photo in photos:
        if "clip" not in cache.get(photo.digest, {}):
            missing.setdefault(photo.digest, photo)
    if missing:
        paths = [str(folder / p.file) for p in missing.values()]
        vectors = list(_clip_image().embed(paths))
        for digest, vector in zip(missing, vectors, strict=True):
            cache.setdefault(digest, {})["clip"] = [float(x) for x in vector]
    return {p.digest: cache[p.digest]["clip"] for p in photos}


def _ocr_for(folder: Path, photo: Photo, cache: dict) -> list[str]:
    entry = cache.setdefault(photo.digest, {})
    if "ocr" not in entry:
        entry["ocr"] = _ocr_lines(folder / photo.file)
    return entry["ocr"]


def fast_content_search(folder: Path, query: str, limit: int = 20, save: bool = False, **filters) -> list[tuple[str, float]]:
    """Ranked CLIP matches using the saved cache: a photo is embedded once, then each search only compares saved numbers."""
    import numpy as np

    photos = search(folder, **filters).photos
    if not photos or not query.strip():
        return []
    cache = load_cache(folder) if save else {}
    vectors = _clip_vectors(folder, photos, cache)
    text = np.asarray(next(iter(_clip_text().embed([query]))), dtype=float)
    matrix = np.asarray([vectors[p.digest] for p in photos], dtype=float)
    scores = matrix @ text / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(text) + 1e-12)
    if save:
        save_cache(folder, cache, {p.digest for p in search(folder).photos})
    ranked = sorted(zip((p.file for p in photos), scores.tolist(), strict=True), key=lambda pair: pair[1], reverse=True)
    return [(name, round(score, 3)) for name, score in ranked[:limit]]


def fast_text_search(folder: Path, text: str, save: bool = False, **filters) -> list[Photo]:
    """Photos whose written text matches `text` (full query syntax, across the whole picture), using saved OCR results (each photo is read once)."""
    photos = search(folder, **filters).photos
    cache = load_cache(folder) if save else {}
    hits = [p for p in photos if matches(text, " ".join(_ocr_for(folder, p, cache)))]
    if save:
        save_cache(folder, cache, {p.digest for p in search(folder).photos})
    return hits


def events(photos: list[Photo]) -> dict[str, list[Photo]]:
    """Photos grouped into events: same calendar day and same place (place "" = no place). Newest first."""
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(f"{photo.taken[:10]} · {photo.place or 'no place'}", []).append(photo)
    return dict(sorted(grouped.items(), reverse=True))


# ---- The photo workspace: virtual albums, reviewed move/copy/rename, side-by-side duplicates and a reversible trash. Nothing here ever deletes a photo. ----
ALBUMS_FILE = "albums.json"  # in CACHE_DIR: album name -> photo digests; an album never moves or copies a file
TRASH_DIR = ".atlas-trash"  # inside the chosen photos folder; hidden, so no search lists it; there is no purge
MANIFEST = "manifest.json"  # in TRASH_DIR: what was put in the trash, from where (private), sealed at rest (SEC-06) like the catalogue
HISTORY = "history.json"  # in TRASH_DIR: the change receipts that undo a change (private), sealed at rest (SEC-06)
KEY_MESSAGE = "The website's Keychain key is not available, so the photo change history and trash cannot be read or written. Nothing was changed."
MAX_NAME = 40
MAX_SHOWN = 200  # photos on one page of the wall
MAX_GROUPS = 25  # duplicate groups compared on one page
MIN_EVENT = 3
KEPT_REVIEWS = 8
KEPT_CHANGES = 200
FAVOURITES = "Favourites"
NO_LINK = {errno.EXDEV, errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK, errno.ENOSYS}  # no hard link possible here
VIEW_KEYS = ("album", "year", "place", "folder", "event", "page")


class WorkspaceError(ValueError):
    """A plain sentence for the owner; nothing was changed."""


def _need_key() -> None:
    """A change or a read of its record needs the key: nothing is ever written in clear, and nothing moves without its record."""
    if cache_box.locked():
        raise WorkspaceError(KEY_MESSAGE)


def _read_private(path: Path, name: str) -> dict:
    """A private record (sealed; a plain file from before SEC-06 is read once). Missing = empty. Never overwritten when it cannot be read."""
    if path.is_symlink() or path.parent.is_symlink():
        raise WorkspaceError("Atlas's own photo data folder is a link, so nothing was read or written.")
    if not path.exists():
        return {}
    _need_key()
    data = cache_box.load_json(path, name)
    if not isinstance(data, dict):  # it may be the only way to restore: a record that cannot be read is left as it is
        raise WorkspaceError("Atlas's saved photo data could not be read. Nothing was changed.")
    return data


def _write_private(path: Path, name: str, data: dict) -> None:
    """Sealed and atomic. The next change after a plain file from before SEC-06 is what seals it: an explicit, reviewed change."""
    if path.is_symlink() or path.parent.is_symlink():
        raise WorkspaceError("Atlas's own photo data folder is a link, so nothing was read or written.")
    path.parent.mkdir(exist_ok=True)
    try:
        cache_box.save_json(path, name, data)
    except cache_box.CacheLocked:
        raise WorkspaceError(KEY_MESSAGE) from None


def photo_albums(folder: Path) -> dict[str, list[str]]:
    """Return the saved photo albums, or an empty mapping when none can be read."""
    data = cache_box.load_json(folder / CACHE_DIR / ALBUMS_FILE, "albums")  # SEC-06: sealed like the labels; empty when no key is active
    return data if isinstance(data, dict) else {}


def set_album(folder: Path, name: str, digests: list[str], add: bool) -> None:
    """Add photos to an album, or remove them when add is False, under the given name."""
    name = name.strip()
    if not 0 < len(name) <= MAX_NAME or not name.isprintable():
        raise WorkspaceError(f"Give an album name of 1 to {MAX_NAME} characters.")
    saved = photo_albums(folder)
    members = set(saved.get(name, []))
    members = members | set(digests) if add else members - set(digests)
    if members:
        saved[name] = sorted(members)
    else:
        saved.pop(name, None)
    try:
        cache_box.save_json(folder / CACHE_DIR / ALBUMS_FILE, "albums", saved)
    except cache_box.CacheLocked:
        raise WorkspaceError("Albums cannot be saved: the website's Keychain key is not available.") from None


# ---- moving bytes ----


def _sha(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _holds(path: Path, digest: str) -> bool:
    """True when `path` is a plain file with exactly these bytes."""
    return not path.is_symlink() and path.is_file() and _sha(path) == digest


def _taken_name(target: Path, error: OSError) -> WorkspaceError:
    failure = WorkspaceError(f"A file named {target.name} is already there. Nothing was replaced.")
    failure.__cause__ = error
    return failure


def _copy(source: Path, target: Path, digest: str) -> None:
    """Copy to a name that must be free, then read the copy back: it is kept only if its bytes are the reviewed ones."""
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError as error:
        raise _taken_name(target, error) from error
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as handle:
            shutil.copyfileobj(handle, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if _sha(target) != digest:
            raise WorkspaceError(f"The copy of {source.name} did not match the original, so it was not kept.")
        shutil.copystat(source, target)  # keeps the file date, which dates a photo without an EXIF date
    except BaseException:
        target.unlink(missing_ok=True)  # only the file this call created
        raise


def _move(source: Path, target: Path, digest: str) -> None:
    """Move one file without ever replacing another: the hard link fails if the target exists. Another volume, or a volume without hard
    links (exFAT), gets a verified copy first; the source goes only after that."""
    try:
        os.link(source, target, follow_symlinks=False)
    except FileExistsError as error:
        raise _taken_name(target, error) from error
    except OSError as error:
        if error.errno not in NO_LINK:
            raise
        _copy(source, target, digest)
    source.unlink()


def _inside(folder: Path, relative: str) -> Path:
    path = folder / relative
    if Path(relative).is_absolute() or ".." in Path(relative).parts or path.is_symlink() or not path.parent.resolve().is_relative_to(folder.resolve()):
        raise WorkspaceError("That is not a file in your photos folder.")
    return path


def _place(folder: Path, where: str) -> Path:
    """A recorded place: relative to the photos folder, or the full path the owner reviewed in another folder or on another drive."""
    if not Path(where).is_absolute():
        return _inside(folder, where)
    path = Path(where)
    if ".." in path.parts or path.is_symlink() or path.parent.resolve() != path.parent:
        raise WorkspaceError("That place is not the folder you reviewed any more. Nothing was changed.")
    if not path.parent.is_dir():
        raise WorkspaceError(f"The folder {path.parent} is not there. Connect its drive, then try again.")
    return path


def _unchanged(folder: Path, relative: str, digest: str) -> Path:
    path = _inside(folder, relative)
    if not _holds(path, digest):
        raise WorkspaceError(f"{relative} changed since you reviewed it. Nothing was changed.")
    return path


def _new_name(source: Path, name: str) -> Path:
    name = name.strip()
    if not name or Path(name).name != name or name.startswith(".") or not name.isprintable() or len(name) > 120:  # noqa: PLR2004
        raise WorkspaceError("Give a plain file name, without folders.")
    if Path(name).suffix.lower() != source.suffix.lower():
        name += source.suffix  # the file type is never changed by a rename
    return source.with_name(name)


# ---- trash ----


def trash_entries(folder: Path) -> dict[str, dict]:
    """Return the entries in the photo trash, refusing a linked trash folder."""
    if (folder / TRASH_DIR).is_symlink():
        raise WorkspaceError("The photo trash is a link, so nothing was read or written.")
    return _read_private(folder / TRASH_DIR / MANIFEST, "manifest")


def _to_trash(folder: Path, path: Path, where: str, digest: str, ident: str) -> None:
    """The record is written before the move, so a crash never leaves a file in the trash that nothing names."""
    _need_key()
    entries = trash_entries(folder)
    (folder / TRASH_DIR).mkdir(exist_ok=True)
    entries[ident] = {"file": where, "digest": digest, "at": datetime.now(UTC).isoformat(timespec="seconds")}
    _write_private(folder / TRASH_DIR / MANIFEST, "manifest", entries)
    _move(path, folder / TRASH_DIR / (ident + path.suffix), digest)


def restore(folder: Path, ident: str) -> str:
    """Restore a photo from the trash and return a notice about the result."""
    _need_key()
    entries = trash_entries(folder)
    entry = entries.get(ident)
    if entry is None:
        raise WorkspaceError("That item is not in the trash.")
    target = _place(folder, entry["file"])
    held = folder / TRASH_DIR / (ident + target.suffix)
    if held.exists() or not _holds(target, entry["digest"]):  # otherwise an earlier, interrupted step already left the photo in its place
        target.parent.mkdir(parents=True, exist_ok=True)
        _move(held, target, entry["digest"])
    del entries[ident]
    _write_private(folder / TRASH_DIR / MANIFEST, "manifest", entries)
    _relocate(folder, set(), {entry["file"]: entry["digest"]})
    return entry["file"]


# ---- reviewed changes: a plan is reviewed, run once, recorded, and can be undone (also after a restart) ----


@dataclass
class ChangeJob:
    """The one reviewed change now running, read by the pages. It can be stopped between files; finished files stay finished and can be undone."""

    status: str = "idle"  # idle | running | done | failed
    total: int = 0
    done: int = 0
    message: str = ""
    stop: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        """Return True while a background photo job is running."""
        return self.status == "running"

    def start(self, total: int, work: Callable[[], str], wait: float = 2.0) -> None:
        """Run `work` in the background and wait briefly: a small change is finished when the page answers."""
        with self.lock:
            if self.running:
                raise WorkspaceError("Another change is still running. Nothing was changed.")
            self.status, self.total, self.done, self.message = "running", total, 0, ""
            self.stop.clear()
        self.thread = threading.Thread(target=self._run, args=(work,), daemon=True)
        self.thread.start()
        self.thread.join(wait)

    def _run(self, work: Callable[[], str]) -> None:
        try:
            self.message = work()
            self.status = "done"
        except WorkspaceError as error:
            self.message, self.status = str(error), "failed"
        except Exception:  # noqa: BLE001 - the owner sees a plain sentence; the details can name a path and are not shown
            self.message, self.status = "The change stopped with an error. Nothing was deleted. Recent changes shows what was finished.", "failed"


def changes(folder: Path) -> list[dict]:
    """The recorded changes, newest first."""
    if (folder / TRASH_DIR).is_symlink():
        raise WorkspaceError("The photo trash is a link, so nothing was read or written.")
    found = _read_private(folder / TRASH_DIR / HISTORY, "history").get("changes", [])
    return found if isinstance(found, list) else []


def _record(folder: Path, change: dict) -> None:
    others = [c for c in changes(folder) if c["id"] != change["id"]]
    _write_private(folder / TRASH_DIR / HISTORY, "history", {"changes": sorted([change, *others], key=lambda c: c["number"], reverse=True)[:KEPT_CHANGES]})


def _folders_to_make(path: Path) -> list[Path]:
    missing = []
    while not path.exists():
        missing.append(path)
        path = path.parent
    return missing


def _check_keeper(folder: Path, plan: dict) -> None:
    if keeper := plan.get("keeper"):
        _unchanged(folder, keeper["file"], keeper["digest"])


def run_change(folder: Path, plan: dict, job: ChangeJob) -> str:
    """Carry out one reviewed plan. Every file and every target is checked before any one is touched, and the record is written first."""
    _need_key()
    kind, items = plan["kind"], plan["items"]
    _check_keeper(folder, plan)
    sources = [_unchanged(folder, item["from"], item["digest"]) for item in items]
    targets = [None if kind == "trash" else _place(folder, item["to"]) for item in items]
    for target in targets:
        if target is not None and (target.exists() or target.is_symlink()):
            raise WorkspaceError(f"A file named {target.name} is already there. Nothing was replaced and nothing was changed.")
    made = list(dict.fromkeys(p for t in targets if t is not None for p in _folders_to_make(t.parent)))
    history = changes(folder)
    change = {
        "id": secrets.token_hex(8),
        "number": max((c["number"] for c in history), default=0) + 1,
        "kind": kind,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "state": "running",
        "done": 0,
        "made": [p.relative_to(folder).as_posix() for p in made],  # only ever inside the photos folder: any other target must already exist
        "items": items,
    }
    _record(folder, change)
    gone: set[str] = set()
    new: dict[str, str] = {}
    try:
        for item, source, target in zip(items, sources, targets, strict=True):
            if job.stop.is_set():
                break
            _check_keeper(folder, plan)
            if target is None:
                _to_trash(folder, source, item["from"], item["digest"], item["to"])
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                (_copy if kind == "copy" else _move)(source, target, item["digest"])
                if not Path(item["to"]).is_absolute():
                    new[item["to"]] = item["digest"]
            if kind != "copy":
                gone.add(item["from"])
            change["done"] += 1
            job.done += 1
        change["state"] = "done" if change["done"] == len(items) else "stopped"
    except BaseException:
        change["state"] = "failed"
        raise
    finally:  # what was finished is recorded and the catalogue follows it, also after a stop or an error
        _record(folder, change)
        _relocate(folder, gone, new)
    stopped = f" Stopped: {len(items) - change['done']} left as they were." if change["state"] == "stopped" else ""
    if kind == "rename":
        return f"Renamed to {Path(items[0]['to']).name}.{stopped}"
    what = {
        "trash": "Moved {} file(s) to the trash.",
        "move": "Moved {} file(s) to " + plan["name"] + ".",
        "copy": "Copied {} file(s) to " + plan["name"] + ".",
    }
    return what[kind].format(change["done"]) + stopped


def _undo_step(folder: Path, kind: str, item: dict, held: dict[str, dict]) -> bool:
    """Whether this file still has something to undo. Raises when undoing would replace or lose anything. The disk decides, not the record,
    so a change that was stopped or interrupted is undone correctly too."""
    if kind == "trash":
        if item["to"] not in held:
            return False
        if _inside(folder, item["from"]).exists() and (folder / TRASH_DIR / (item["to"] + Path(item["from"]).suffix)).exists():
            raise WorkspaceError(f"A file is already there under the old name {item['from']}. Nothing was undone.")
        return True
    now = _place(folder, item["to"])
    if kind == "copy":
        if now.exists() and not _holds(now, item["digest"]):
            raise WorkspaceError(f"The copy {item['to']} changed since. Nothing was undone.")
        return now.exists()
    before = _inside(folder, item["from"])
    if _holds(before, item["digest"]):
        return False  # never moved, or already back
    if before.exists():
        raise WorkspaceError(f"Another file is already there under the old name {item['from']}. Nothing was undone.")
    if not _holds(now, item["digest"]):
        raise WorkspaceError(f"{item['to']} was moved or changed since. Nothing was undone.")
    return True


def undo_change(folder: Path, ident: str, job: ChangeJob) -> str:
    """Put every file of one change back. All files are checked first. A copy goes to the trash: nothing is ever deleted."""
    _need_key()
    change = next((c for c in changes(folder) if c["id"] == ident), None)
    if change is None or change["state"] == "undone":
        raise WorkspaceError("That change is already undone or not recorded. Nothing was changed.")
    kind, held = change["kind"], trash_entries(folder)
    steps = [item for item in change["items"] if _undo_step(folder, kind, item, held)]
    job.total = len(steps)
    for item in steps:
        if kind == "trash":
            restore(folder, item["to"])
        elif kind == "copy":
            _to_trash(folder, _place(folder, item["to"]), item["to"], item["digest"], secrets.token_hex(8))
            _relocate(folder, {item["to"]}, {})
        else:
            before = _inside(folder, item["from"])
            before.parent.mkdir(parents=True, exist_ok=True)
            _move(_place(folder, item["to"]), before, item["digest"])
            _relocate(folder, {item["to"]}, {item["from"]: item["digest"]})
        job.done += 1
    for made in change["made"]:  # the folders this change created, deepest first; one that holds anything stays
        with contextlib.suppress(OSError):
            _inside(folder, made).rmdir()
    change["state"] = "undone"
    _record(folder, change)
    return f"Undone: {len(steps)} file(s) {'moved to the trash' if kind == 'copy' else 'put back'}."


# ---- planning ----


def _destination(folder: Path, typed: str) -> tuple[str, Path]:
    """(name for the owner, folder path) of a move or copy: a folder inside the photos folder (made if new), or an existing folder elsewhere."""
    text = typed.strip().strip("'\"").strip()
    if not text or not text.isprintable():
        raise WorkspaceError("Type the folder to put the photos in.")
    path = Path(text).expanduser()
    if path.is_absolute():
        path = path.resolve()
        if not path.is_dir() or path == Path("/"):
            raise WorkspaceError(f"There is no folder {text}. Connect its drive, or type a folder that exists.")
        if not path.is_relative_to(folder.resolve()):
            if any(part.startswith(".") for part in path.parts):
                raise WorkspaceError("Hidden folders cannot be used.")
            return str(path), path
        path = path.relative_to(folder.resolve())
    if any(part == ".." or part.startswith(".") for part in path.parts):
        raise WorkspaceError("Give a folder name without dots in front.")
    target = folder / path
    if not target.resolve().is_relative_to(folder.resolve()) or (target.exists() and not target.is_dir()):
        raise WorkspaceError("That is not a folder in your photos folder.")
    return path.as_posix() if path.parts else "the top of your photos folder", target


def _free_name(target: Path, used: set[str]) -> Path:
    """`target`, or the first "name (2)" that is free on the disk and in this plan (compared without case, as macOS does)."""
    candidate, number = target, 2
    while candidate.exists() or candidate.is_symlink() or str(candidate).casefold() in used:
        candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")
        number += 1
    return candidate


def plan_transfer(folder: Path, chosen: list[Photo], typed: str, kind: str, clash: str) -> dict:
    """The exact list of a move or copy. A taken name gets a number, or that photo is left where it is; nothing is ever replaced."""
    name, target = _destination(folder, typed)
    outside = not target.resolve().is_relative_to(folder.resolve())
    used: set[str] = set()
    items, left = [], []
    for photo in chosen:
        wanted = target / Path(photo.file).name
        if kind == "move" and wanted == folder / photo.file:
            left.append(f"{photo.file} is already in that folder.")
            continue
        free = _free_name(wanted, used)
        if free != wanted and clash == "skip":
            left.append(f"{photo.file} stays where it is: the name {wanted.name} is taken there.")
            continue
        used.add(str(free).casefold())
        to = str(free) if outside else free.relative_to(folder).as_posix()
        items.append({"from": photo.file, "to": to, "digest": photo.digest, "numbered": free != wanted})
    if not items:
        raise WorkspaceError("Nothing to do. " + " ".join(left)[:150])
    size = sum(p.size_bytes for p in chosen if any(i["from"] == p.file for i in items))
    if (kind == "copy" or outside) and shutil.disk_usage(target if target.exists() else folder).free < size:
        raise WorkspaceError("There is not enough free space there. Nothing was changed.")
    return {"kind": kind, "items": items, "name": name, "left": left, "outside": outside, "bytes": size}


def _trash_plan(photos: list[Photo]) -> dict:
    items = [{"from": p.file, "to": secrets.token_hex(8), "digest": p.digest} for p in photos]
    return {"kind": "trash", "items": items, "name": "", "left": [], "outside": False, "bytes": sum(p.size_bytes for p in photos)}


def _review(reviews: dict, plan: dict) -> str:
    """The exact files, held in memory under a single-use token: confirming acts on this list and nothing else."""
    token = secrets.token_urlsafe(16)
    reviews[token] = plan
    for old in list(reviews)[:-KEPT_REVIEWS]:
        reviews.pop(old, None)
    kind, items = plan["kind"], plan["items"]
    rows = "".join(
        f"<li><img src='/thumb?f={quote(i['from'])}' alt='' loading='lazy'><span>{_e(i['from'])}"
        + ("" if kind == "trash" else f"<br>to <strong>{_e(i['to'])}</strong>{' (new number: that name is taken)' if i.get('numbered') else ''}")
        + "</span></li>"
        for i in items
    )
    what = {
        "rename": f"Rename to {_e(plan['name'])}",
        "trash": f"Move {len(items)} file(s) to the trash (you can restore them)",
        "move": f"Move {len(items)} file(s) to {_e(plan['name'])}",
        "copy": f"Copy {len(items)} file(s) to {_e(plan['name'])}",
    }[kind]
    left = "".join(f"<li>{_e(text)}</li>" for text in plan["left"])
    away = "<p>That folder is outside your photos folder, so Atlas will not show these photos there.</p>" if plan["outside"] and kind == "move" else ""
    if keeper := plan.get("keeper"):
        trashed = ", ".join(_e(i["from"]) for i in items) or "none"
        away += f"<p>Keeping {_e(keeper['file'])}. Moving to the trash: {trashed}. The kept file is rechecked before any file moves.</p>"
    return (
        f"<h2>Review: {what}</h2><p>{plan['bytes']} bytes in all. No file is replaced, and you can undo this.</p>{away}"
        f"<ul class='picked'>{rows}</ul>{f'<h3>Left as they are</h3><ul>{left}</ul>' if left else ''}"
        f"<form method='post' action='/photos/act'><input type='hidden' name='token' value='{token}'>"
        "<button name='action' value='confirm'>Confirm</button></form><p><a href='/photos/index'>Cancel</a></p>"
    )


# ---- the pages ----


def _e(value: object) -> str:
    return html.escape(str(value))


def _link(path: str, view: dict[str, str], **changed: str) -> str:
    kept = {k: v for k, v in {**view, **changed}.items() if v}
    return _e(path + ("?" + urlencode(kept) if kept else ""))


def in_view(folder: Path, photos: list[Photo], view: dict[str, str]) -> list[Photo]:
    """The photos of one album, year, place, folder or event (or a combination), in the order given."""
    album = set(photo_albums(folder).get(view["album"], [])) if view.get("album") else None
    return [
        p
        for p in photos
        if (album is None or p.digest in album)
        and p.taken.startswith(view.get("year", ""))
        and view.get("place", "") in ("", p.place)
        and view.get("folder", "") in ("", p.album)
        and view.get("event", "") in ("", f"{p.taken[:10]} · {p.place or 'no place'}")
    ]


def _card(photo: Photo, labels: dict, view: dict[str, str]) -> str:
    label = f"<br>label: {_e(', '.join(labels[photo.digest]))}" if labels.get(photo.digest) else ""
    return (
        f"<label class='card'><input type='checkbox' name='f' value='{_e(photo.file)}' aria-label='Select {_e(photo.file)}'> "
        f"<img src='/thumb?f={quote(photo.file)}' alt='{_e(photo.file)}' loading='lazy' style='max-width:100%'>"
        f"<br><span style='overflow-wrap:anywhere'>{_e(photo.file)}</span><br><small>{_e(photo.taken[:10])}{label}</small>"
        f"<br><span><a href='{_link('/photos/view', view, f=photo.file)}' aria-label='Open {_e(photo.file)}'>Open</a></span></label>"
    )


def _tools(folder: Path, photos: list[Photo], view: dict[str, str]) -> str:
    """Every action on the ticked photos (or on the one open photo). Anything that touches a file is reviewed first."""
    known = "".join(f"<option value='{_e(name)}'>" for name in albums(photos) if name)
    named = "".join(f"<option value='{_e(name)}'>" for name in sorted(photo_albums(folder)))
    return (
        f"<p><button name='action' value='favourite-add'>Add to {FAVOURITES}</button> <button name='action' value='favourite-remove'>Remove from {FAVOURITES}</button></p>"
        f"<p><label>Album <input name='album' list='albums' maxlength='{MAX_NAME}' value='{_e(view.get('album', ''))}'></label> "
        "<button name='action' value='album-add'>Add to album</button> <button name='action' value='album-remove'>Remove from album</button></p>"
        "<p><label>Label <input name='label' maxlength='40'></label> <button name='action' value='label-add'>Label selected</button> "
        "<button name='action' value='label-remove'>Remove label</button></p>"
        "<p><label>Folder <input name='target' list='folders' maxlength='400' placeholder='Trips/Porto or /Volumes/Drive/Photos'></label> "
        "<label>If a name is taken there <select name='clash'><option value='number'>Add a number to the new name</option>"
        "<option value='skip'>Leave that photo where it is</option></select></label> "
        "<button name='action' value='move-review'>Review move</button> <button name='action' value='copy-review'>Review copy</button></p>"
        "<p><label>New file name <input name='name' maxlength='120'></label> <button name='action' value='rename-review'>Review rename</button></p>"
        "<p><button name='action' value='trash-review'>Review moving to trash</button></p>"
        f"<datalist id='albums'>{named}</datalist><datalist id='folders'>{known}</datalist>"
    )


def last_change(folder: Path) -> str:
    """The newest change that can still be undone, with its Undo button. It is read from the saved record, so it survives a restart."""
    newest = next(iter(changes(folder)), None)
    if newest is None or newest["state"] in ("undone", "running"):
        return ""
    return f"<div class='card'><p>Last change: {_e(_said(newest))} {_undo_form(newest)}</p></div>"


def _said(change: dict) -> str:
    verb = {"trash": "moved to the trash", "move": "moved", "copy": "copied", "rename": "renamed"}[change["kind"]]
    state = {"undone": " Undone.", "stopped": " Stopped part way.", "failed": " Ended with an error part way."}.get(change["state"], "")
    return f"{change['done']} of {len(change['items'])} file(s) {verb}.{state}"


def _undo_form(change: dict) -> str:
    return (
        f"</p><form method='post' action='/photos/act'><input type='hidden' name='id' value='{_e(change['id'])}'>"
        "<button name='action' value='undo'>Undo</button> <a href='/photos/changes'>All changes</a></form><p>"
    )


def grid(folder: Path, photos: list[Photo], labels: dict, view: dict[str, str] | None = None) -> str:
    """The photo wall by month, with multi-select, the ways to browse it and the actions on the selection."""
    view = view or {}
    where = {k: v for k, v in view.items() if k != "page"}
    shown = in_view(folder, photos, where)
    pages = max(1, -(-len(shown) // MAX_SHOWN))
    wanted = view.get("page", "")
    page = min(int(wanted) if wanted.isascii() and wanted.isdigit() else 1, pages) or 1
    part = shown[(page - 1) * MAX_SHOWN : page * MAX_SHOWN]
    title = " · ".join(v for v in where.values() if v) or "Your photos"
    # One segmented control with three choices (All, Places, Recent); the other Photos routes stay reachable by address.
    nav = (
        "<nav class='segmented' aria-label='Photos view'>"
        "<a href='/photos/index' aria-current='page'>All</a><a href='/photos/places'>Places</a><a href='/photos/changes'>Recent</a></nav>"
    )
    if not part:
        return f"<h2>{_e(title)}</h2>{nav}<p><a class='btn' href='/settings'>Add photos</a></p>"
    months: dict[str, list[Photo]] = {}
    for photo in part:
        months.setdefault(photo.taken[:7], []).append(photo)
    wall = "".join(
        f"<h3>{_e(datetime.strptime(month, '%Y-%m').replace(tzinfo=UTC).strftime('%B %Y'))}</h3><div class='grid'>{''.join(_card(p, labels, where) for p in group)}</div>"
        for month, group in months.items()
    )
    older = f"<a href='{_link('/photos/index', where, page=str(page + 1))}'>Older photos</a>" if page < pages else ""
    newer = f"<a href='{_link('/photos/index', where, page=str(page - 1))}'>Newer photos</a>" if page > 1 else ""
    paging = f"<p class='pill-row'>{newer}{older}</p><p><small>Page {page} of {pages}, {len(shown)} photos.</small></p>" if pages > 1 else ""
    return (
        f"<h2>{_e(title)}</h2>{nav}<form method='post' action='/photos/act' id='wall'>"
        f"{wall}<details class='quiet-tools' open><summary>With the ticked photos</summary>{_tools(folder, photos, view)}</details></form>{paging}"
    )


def _facts(photo: Photo) -> str:
    size = f"{photo.width} x {photo.height} pixels, " if photo.width else ""
    return (
        f"{size}{photo.size_bytes} bytes<br>{_e(photo.taken[:19].replace('T', ' '))}, date from {'the photo (EXIF)' if photo.source == 'exif' else 'the file'}"
        f"<br>{_e(photo.place or 'no place')}<br>in {_e(photo.album or 'the top folder')}"
    )


KEYS = """<script>addEventListener('keydown',function(e){if(e.target.closest('input,select,textarea')||e.metaKey||e.ctrlKey||e.altKey)return;
var a=e.key==='ArrowLeft'?document.getElementById('newer'):e.key==='ArrowRight'?document.getElementById('older'):null;if(a)location.href=a.href;});</script>"""


def photo_view(folder: Path, photos: list[Photo], labels: dict, view: dict[str, str]) -> str:
    """One selected photo, large, with its facts, albums, labels and actions. Older and Newer stay inside the album, year, place or event."""
    where = {k: v for k, v in view.items() if k not in ("f", "page")}
    shown = in_view(folder, photos, where)
    at = next((n for n, p in enumerate(shown) if p.file == view.get("f")), None)
    if at is None:
        raise WorkspaceError("That photo is not here any more. It may have been moved, renamed or put in the trash.")
    photo = shown[at]
    newer = f"<a id='newer' href='{_link('/photos/view', where, f=shown[at - 1].file)}'>Newer</a>" if at else ""
    older = f"<a id='older' href='{_link('/photos/view', where, f=shown[at + 1].file)}'>Older</a>" if at + 1 < len(shown) else ""
    kept = [name for name, members in sorted(photo_albums(folder).items()) if photo.digest in members]
    copies = sum(p.digest == photo.digest for p in photos) - 1
    alike = f"<p><a href='/photos/duplicates'>{copies} identical file(s): compare</a></p>" if copies else ""
    return (
        f"<p class='pill-row'><a href='{_link('/photos/index', where)}'>Back to {_e(' · '.join(v for v in where.values() if v) or 'all photos')}</a>{newer}{older}</p>"
        f"<figure class='viewer'><img src='/photos/image?f={quote(photo.file)}' alt='{_e(photo.file)}'><figcaption>{_e(photo.file)} ({at + 1} of {len(shown)})</figcaption></figure>"
        f"<div class='card'><h2>About this photo</h2><p>{_facts(photo)}</p><p>Albums: {_e(', '.join(kept) or 'none')}<br>Labels: {_e(', '.join(labels.get(photo.digest, [])) or 'none')}</p>{alike}</div>"
        f"<form method='post' action='/photos/act' class='card quiet-tools'><h2>With this photo</h2><input type='hidden' name='f' value='{_e(photo.file)}'>"
        f"<input type='hidden' name='from' value='view'>{_tools(folder, photos, {})}</form>{KEYS}"
    )


def _comparison(photo: Photo, labels: dict, choice: str, note: str) -> str:
    label = f"<br>label: {_e(', '.join(labels[photo.digest]))}" if labels.get(photo.digest) else ""
    return (
        f"<div class='card'><a href='{_link('/photos/view', {}, f=photo.file)}' aria-label='Open {_e(photo.file)}'><img src='/photos/image?f={quote(photo.file)}' alt='{_e(photo.file)}' loading='lazy'></a>"
        f"<p><strong>{_e(photo.file)}</strong><br><small>{_facts(photo)}{label}{note}</small></p>{choice}</div>"
    )


def duplicates_view(photos: list[Photo], labels: dict, view: dict[str, str] | None = None) -> str:
    """Exact copies, then photos that look alike, side by side. The owner chooses what stays; nothing is chosen for the trash in advance."""
    by_name = {p.file: p for p in photos}
    exact, near = duplicates(photos), near_duplicates(photos)
    view = view or {}
    pages = max(1, -(-max(len(exact), len(near)) // MAX_GROUPS))
    raw = view.get("page", "")
    page = max(1, min(int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= MAX_PAGE_DIGITS else 1, pages))
    start, end = (page - 1) * MAX_GROUPS, page * MAX_GROUPS
    out = []
    for files in exact[start:end]:
        cards = "".join(
            _comparison(
                by_name[name],
                labels,
                f"<p><label><input type='radio' name='keep' value='{_e(name)}' required> Keep this one</label></p>",
                "",
            )
            for name in files
        )
        out.append(
            f"<form method='post' action='/photos/act'><h2>Exact duplicates: {len(files)} identical files</h2><div class='compare'>{cards}</div>"
            f"<input type='hidden' name='group' value='{_e(by_name[files[0]].digest)}'>"
            + "".join(f"<input type='hidden' name='member' value='{_e(name)}'>" for name in files)
            + "<p><button name='action' value='duplicates-review'>Review moving the others to trash</button></p></form>"
        )
    if not exact:
        out.append("<p>No exact duplicates (files with identical bytes).</p>")
    for group in near[start:end]:
        cards = "".join(
            _comparison(
                photo,
                labels,
                f"<p><label><input type='checkbox' name='f' value='{_e(photo.file)}'> Move this one to the trash</label></p>",
                f"<br>{NEAR_POINTS - points} of {NEAR_POINTS} shape points match the first photo"
                if number
                else "<br>the reference photo: the others are compared with it",
            )
            for number, (photo, points) in enumerate(group)
        )
        out.append(
            f"<form method='post' action='/photos/act'><h2>Look alike: {len(group)} different files</h2>"
            f"<p>Their shapes and colours are close, but they are not the same file. Look at each before you choose.</p><div class='compare'>{cards}</div>"
            + "".join(f"<input type='hidden' name='group' value='{_e(photo.file)}'>" for photo, _ in group)
            + "<p><button name='action' value='near-review'>Review moving the ticked ones to trash</button></p></form>"
        )
    if not near:
        out.append("<p>No photos that look alike.</p>")
    out.append(_blurred(photos[:], labels))
    previous = f"<a href='{_link('/photos/duplicates', {}, page=str(page - 1))}'>Previous groups</a>" if page > 1 else ""
    following = f"<a href='{_link('/photos/duplicates', {}, page=str(page + 1))}'>Next groups</a>" if page < pages else ""
    missing = sum(not p.look for p in photos)
    note = f"<p>{missing} saved photos have no current shape/colour comparison fingerprint; look-alike coverage is partial.</p>" if missing else ""
    return note + "".join(out) + f"<p>Page {page} of {pages} · {len(exact)} exact groups · {len(near)} look-alike groups.</p><p>{previous} {following}</p>"


def _blurred(photos: list[Photo], labels: dict) -> str:
    """The photos with nothing sharp in them, newest first; none is ticked in advance."""
    soft = sorted((p for p in photos if p.blurred), key=lambda p: (p.taken, p.file), reverse=True)
    if not soft:
        return "<p>No blurred photos.</p>"
    cards = "".join(
        _comparison(p, labels, f"<p><label><input type='checkbox' name='f' value='{_e(p.file)}'> Move this one to the trash</label></p>", "")
        for p in soft[:MAX_GROUPS]
    )
    more = f" The first {MAX_GROUPS} are shown." if len(soft) > MAX_GROUPS else ""
    return (
        f"<form method='post' action='/photos/act'><h2>Blurred: {len(soft)} photos</h2><p>Nothing in these looks sharp. Look before you choose.{more}</p>"
        f"<div class='compare'>{cards}</div><p><button name='action' value='trash-review'>Review moving the ticked ones to trash</button></p></form>"
    )


def trash_view(folder: Path) -> str:
    """Render the photo trash list with restore controls."""
    rows = "".join(
        f"<li><img src='/thumb?f={quote(TRASH_DIR + '/' + ident + Path(entry['file']).suffix)}' alt='' loading='lazy'>"
        f"<span>{_e(entry['file'])} <small>({_e(entry['at'])})</small></span><form method='post' action='/photos/act'>"
        f"<input type='hidden' name='id' value='{_e(ident)}'><button name='action' value='restore'>Restore</button></form></li>"
        for ident, entry in trash_entries(folder).items()
    )
    listed = f"<ul class='picked'>{rows}</ul>" if rows else "<p>The trash is empty.</p>"
    return f"<p>Atlas never empties this trash. The files stay in the {TRASH_DIR} folder inside your photos folder.</p>{listed}"


def changes_view(folder: Path, job: ChangeJob) -> str:
    """The receipts of every move, copy, rename and trash, newest first, each with Undo; and the progress of a running change."""
    top = ""
    if job.running:
        top = (
            f"<div class='card'><p role='status'>Working: {job.done} of {job.total} file(s) done.</p><progress value='{job.done}' max='{job.total or 1}' aria-label='Files done'></progress>"
            "<form method='post' action='/photos/act'><button name='action' value='stop-change'>Stop after this file</button></form></div>"
        )
    elif job.message:
        top = f"<p role='status'>{_e(job.message)}</p>"
    out = []
    for change in changes(folder):
        rows = "".join(f"<li>{_e(i['from'])}{'' if change['kind'] == 'trash' else ' to ' + _e(i['to'])}</li>" for i in change["items"])
        said = "Interrupted. " if change["state"] == "running" and not job.running else ""
        undo = "" if change["state"] == "undone" or job.running else _undo_form(change)
        out.append(
            f"<div class='card'><p><strong>{said}{_e(_said(change))}</strong> <small>{_e(change['at'])}</small> {undo}</p><details><summary>The files</summary><ul>{rows}</ul></details></div>"
        )
    return top + ("".join(out) or "<p>No photo was moved, copied, renamed or put in the trash yet.</p>")


# ---- the actions ----


def act(folder: Path, photos: list[Photo], reviews: dict, form: dict[str, list[str]], job: ChangeJob) -> tuple[str, str]:
    """One workspace action. Returns (notice, review html); only one is non-empty. Only files now listed in the folder can be chosen."""

    def one(key: str) -> str:
        return form.get(key, [""])[0]

    action = one("action")
    if action == "stop-change":
        job.stop.set()
        return "Stopping after the current file. Finished files can be undone.", ""
    if job.running:
        raise WorkspaceError("Another change is still running. Nothing was changed.")
    if action in ("confirm", "undo"):
        if action == "undo":
            ident = one("id")
            job.start(0, lambda: undo_change(folder, ident, job))
        else:
            plan = reviews.pop(one("token"), None)
            if plan is None:
                raise WorkspaceError("That review was already used or is gone. Nothing was changed.")
            job.start(len(plan["items"]), lambda: run_change(folder, plan, job))
        return job.message or "Still working.", ""
    if action == "restore":
        return f"Restored {restore(folder, one('id'))}.", ""
    return _act_on_photos(folder, photos, reviews, form)


def _curator_album(folder: Path, chosen: list[Photo], form: dict[str, list[str]]) -> tuple[str, str]:
    basis = {}
    for entry in form.get("basis", []):
        digest, separator, name = entry.partition(":")
        if separator and name not in basis:
            basis[name] = digest
    if any(basis.get(p.file) != p.digest for p in chosen) or len(chosen) != len(set(form.get("f", []))):
        raise WorkspaceError("The curated selection changed. Review it again; nothing was saved.")
    for photo in chosen:
        _unchanged(folder, photo.file, photo.digest)
    set_album(folder, form.get("album", [""])[0], [p.digest for p in chosen], True)
    return f"Album updated for {len(chosen)} reviewed photo(s). No file was moved.", ""


def _act_on_photos(folder: Path, photos: list[Photo], reviews: dict, form: dict[str, list[str]]) -> tuple[str, str]:
    """The actions that start from photos now listed in the folder: a duplicate review or a multi-selection."""

    def one(key: str) -> str:
        return form.get(key, [""])[0]

    action = one("action")
    by_name = {p.file: p for p in photos}
    if action == "duplicates-review":
        keep = by_name.get(one("keep"))
        members = set(form.get("member", []))
        if keep is None or keep.digest != one("group") or keep.file not in members or len(members) < MIN_DUPLICATE_MEMBERS:
            raise WorkspaceError("Choose which copy to keep in the shown group.")
        if any(name not in by_name or by_name[name].digest != keep.digest for name in members):
            raise WorkspaceError("The shown group changed. Review it again; nothing was changed.")
        _unchanged(folder, keep.file, keep.digest)
        plan = _trash_plan([by_name[name] for name in sorted(members) if name != keep.file])
        plan["keeper"] = {"file": keep.file, "digest": keep.digest}
        return "", _review(reviews, plan)
    chosen = [by_name[f] for f in dict.fromkeys(form.get("f", [])) if f in by_name]
    if not chosen:
        raise WorkspaceError("Select at least one photo first.")
    if action == "near-review":
        group = set(form.get("group", []))
        selected = {p.file for p in chosen}
        if not selected <= group or not group <= set(by_name) or not group - selected:
            raise WorkspaceError("Leave at least one photo of the shown group unticked. Nothing was changed.")
        keeper = by_name[sorted(group - selected)[0]]
        _unchanged(folder, keeper.file, keeper.digest)
        plan = _trash_plan(chosen)
        plan["keeper"] = {"file": keeper.file, "digest": keeper.digest}
        return "", _review(reviews, plan)
    if action == "curator-album":
        return _curator_album(folder, chosen, form)
    if action in ("album-add", "album-remove", "favourite-add", "favourite-remove"):
        name = FAVOURITES if action.startswith("favourite") else one("album")
        set_album(folder, name, [p.digest for p in chosen], action.endswith("-add"))
        return f"Album updated for {len(chosen)} photo(s). No file was moved.", ""
    if action in ("label-add", "label-remove"):
        from atlas_index import change_label

        for photo in chosen:
            change_label(folder, photo.file, one("label"), action == "label-add")
        return f"Label updated for {len(chosen)} photo(s).", ""
    return "", _review(reviews, _file_plan(folder, chosen, action, form))


def _file_plan(folder: Path, chosen: list[Photo], action: str, form: dict[str, list[str]]) -> dict:
    if action == "rename-review":
        if len(chosen) != 1:
            raise WorkspaceError("Select exactly one photo to rename.")
        photo = chosen[0]
        target = _new_name(folder / photo.file, form.get("name", [""])[0])
        if target.exists():
            raise WorkspaceError(f"A file named {target.name} is already there. Nothing was replaced.")
        item = {"from": photo.file, "to": target.relative_to(folder).as_posix(), "digest": photo.digest}
        return {"kind": "rename", "items": [item], "name": target.name, "left": [], "outside": False, "bytes": photo.size_bytes}
    if action in ("move-review", "copy-review"):
        return plan_transfer(folder, chosen, form.get("target", [""])[0], action.removesuffix("-review"), form.get("clash", ["number"])[0])
    if action in ("trash-review", "near-review"):
        return _trash_plan(chosen)
    raise WorkspaceError("That action is not available.")
