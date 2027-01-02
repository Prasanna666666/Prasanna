"""Read-only bounded reuse of the historical Atlas/Aperture SQLite catalogue.

The supported schema is the actual migrations 4–15 in historical commit
b58e90250bbfc9d305559d5ff654a77e2535e09f. No arbitrary SQLite, old absolute
paths, SQLite migration, original-byte hash or external lookup is performed.
The selected folder must contain the old Aperture/data/aperture.db and the
originals at the recorded relative paths. Unknown formats remain untouched.
"""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

MAX_ROWS = 1000
MIN_VERSION = 4
MAX_VERSION = 15
METADATA_VERSION = 7
MAX_LATITUDE, MAX_LONGITUDE, MAX_RELATIVE = 90, 180, 1024
WINDOW_IDS = 500  # saved ids examined per statement: a page of non-image rows is walked in small steps, never aborted
MAX_WINDOWS = 200  # per call: at most this many windows, then a resumable page is returned
DIGEST = re.compile(r"[0-9a-f]{64}")
KINDS = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".gif": "gif", ".webp": "webp", ".heic": "heif", ".heif": "heif"}
REQUIRED = {
    "id",
    "rel_path",
    "kind",
    "size",
    "mtime",
    "width",
    "height",
    "taken_at",
    "taken_exif",
    "gps_lat",
    "gps_lon",
    "place",
    "sha256",
    "meta_done",
    "missing",
    "error",
}


def _position(lat: object, lon: object) -> tuple[float | None, float | None]:
    if type(lat) in (float, int) and type(lon) in (float, int) and -MAX_LATITUDE <= lat <= MAX_LATITUDE and -MAX_LONGITUDE <= lon <= MAX_LONGITUDE:
        return float(lat), float(lon)
    return None, None


def _safe_relative(folder: Path, raw: object) -> Path | None:
    if not isinstance(raw, str) or not raw or len(raw) > MAX_RELATIVE:
        return None
    rel = Path(raw)
    if rel.is_absolute() or any(part in ("..", ".") or part.startswith(".") for part in rel.parts) or rel.suffix.lower() not in KINDS:
        return None
    # Do not follow links even if they end up in the same root.
    current = folder.resolve()
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return None
    return current if current.is_file() else None


def _row(folder: Path, item: sqlite3.Row, maximum_bytes: int) -> tuple[str, dict] | None:
    path = _safe_relative(folder, item["rel_path"])
    digest = item["digest"]
    if path is None or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        return None
    st = path.stat()
    stamp, size = item["mtime"], item["size"]
    if (
        type(stamp) not in (float, int)
        or not math.isfinite(stamp)
        or stamp != st.st_mtime
        or type(size) is not int
        or size != st.st_size
        or not 0 < size <= maximum_bytes
    ):
        return None
    taken = item["taken_at"]
    try:
        day = datetime.fromisoformat(taken).isoformat()
    except (TypeError, ValueError):
        return None
    width, height = item["width"], item["height"]
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        return None
    lat, lon = _position(item["gps_lat"], item["gps_lon"])
    place = item["place"] if lat is not None and isinstance(item["place"], str) else ""
    parent = Path(item["rel_path"]).parent
    return item["rel_path"], {
        "size_bytes": st.st_size,
        "mtime": st.st_mtime_ns,
        "taken": day,
        "source": "exif" if item["taken_exif"] == 1 else "file",
        "kind": KINDS[path.suffix.lower()],
        "album": "" if parent == Path(".") else parent.as_posix(),
        "place": place[:200],
        "digest": digest,
        "width": width,
        "height": height,
        "look": "",
        "blurred": False,  # not judged: the original is not opened
        "lat": lat,
        "lon": lon,
    }


_SCAN_WITH_METADATA = (
    "SELECT i.id,i.rel_path,i.size,i.mtime,i.width,i.height,i.taken_at,i.taken_exif,i.gps_lat,i.gps_lon,i.place,"
    "CASE WHEN i.sha256 IS NOT NULL AND i.sha256<>'' AND f.sha256 IS NOT NULL AND i.sha256<>f.sha256 THEN NULL ELSE COALESCE(NULLIF(i.sha256,''),f.sha256) END AS digest "
    "FROM items i LEFT JOIN file_metadata f ON f.item_id=i.id "
    "WHERE i.id>? AND i.id<=? AND i.kind='image' AND i.missing=0 AND i.meta_done=1 AND i.error IS NULL ORDER BY i.id"
)
_SCAN_PLAIN = (
    "SELECT i.id,i.rel_path,i.size,i.mtime,i.width,i.height,i.taken_at,i.taken_exif,i.gps_lat,i.gps_lon,i.place,i.sha256 AS digest "
    "FROM items i WHERE i.id>? AND i.id<=? AND i.kind='image' AND i.missing=0 AND i.meta_done=1 AND i.error IS NULL ORDER BY i.id"
)


def _read(db: Path, folder: Path, maximum_bytes: int, stopped: Callable[[], bool], after: int) -> tuple[dict[str, dict], str, int | None]:
    connection = sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.row_factory = sqlite3.Row
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if not MIN_VERSION <= version <= MAX_VERSION:
            return {}, "Historical catalogue format not supported. Nothing migrated.", None
        columns = {row[1] for row in connection.execute("PRAGMA table_info(items)")}
        if not columns >= REQUIRED:
            return {}, "Historical catalogue structure not recognised. Nothing migrated.", None
        # Each statement covers only the ids in its window, so a long run of non-image rows is walked
        # window by window; the cursor always advances and a page is never discarded.
        # Only the minimal metadata is read: no names of people, embeddings, OCR, captions, paths on the old volume, or previews.
        sql = _SCAN_WITH_METADATA if version >= METADATA_VERSION else _SCAN_PLAIN
        highest = connection.execute("SELECT COALESCE(MAX(id),0) FROM items").fetchone()[0]
        rows: dict[str, dict] = {}
        count, cursor, windows = 0, after, 0
        while cursor < highest:
            if stopped() or count >= MAX_ROWS or windows >= MAX_WINDOWS:
                return rows, _page_notice(version, rows, count, more=True), cursor
            windows += 1
            upper = cursor + WINDOW_IDS
            for item in connection.execute(sql, (cursor, upper)):
                if stopped() or count >= MAX_ROWS:
                    return rows, _page_notice(version, rows, count, more=True), cursor
                count += 1
                cursor = item["id"]
                row = _row(folder, item, maximum_bytes)
                if row is not None:
                    rows[row[0]] = row[1]
            cursor = max(cursor, upper)
        return rows, _page_notice(version, rows, count, more=False), None
    finally:
        connection.close()


def _page_notice(version: int, rows: dict, examined: int, *, more: bool) -> str:
    if more:
        return f"Historical Aperture catalogue version {version}: {len(rows)} matching saved record(s) reused from {examined} examined. More saved rows are available; no original files reindexed."
    return f"Historical Aperture catalogue version {version}: {len(rows)} matching saved record(s) reused from {examined} examined (unmatched or unhashed records not imported). Original files were not reindexed."


def stamp(folder: Path) -> str | None:
    """Return a stamp for the legacy photo library database, or None when it cannot be read."""
    db = folder.resolve() / "Aperture" / "data" / "aperture.db"
    try:
        if db.resolve() != db or not db.is_file():
            return None
        st = db.stat()
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return None


def read(folder: Path, maximum_bytes: int, stopped: Callable[[], bool], after: int = 0) -> tuple[dict[str, dict], str, int | None]:
    """Read the legacy photo library database within the byte limit and return its rows and a note."""
    db = folder.resolve() / "Aperture" / "data" / "aperture.db"
    if stopped() or not db.is_file():
        return {}, "", None
    try:
        if db.resolve() != db or (Path(str(db) + "-wal").is_file() and Path(str(db) + "-wal").stat().st_size):
            return {}, "Historical catalogue has a link or active journal. Review a closed catalogue; nothing migrated.", None
        return _read(db, folder, maximum_bytes, stopped, after)
    except (OSError, sqlite3.Error, ValueError):
        return {}, "Historical catalogue could not be checked within the read limit. Nothing migrated.", None
