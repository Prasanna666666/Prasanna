"""The photos index: the owner's photos folder with every detail each file holds (file facts and EXIF), in an encrypted store.

It has the same shape the Core expects from an index (coverage, get, search, fingerprints, run, purge, pause_growth, rebuild_state,
close), so the shared loops and the revocation purge work on it. Each run rebuilds the rows from the folder in one transaction, so an
unchanged folder gives the same index and a removed file leaves it. What a photo shows (PHO-04) is kept with its details once it has been looked at.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kit.db import connect

from .evidence import StoredSource, sha256_text
from .grouping import photo_groups
from .photo_folder import MAX_FILES, Entry, file_details, read_entries
from .photo_look import seen_text
from .records import Record, RecordError

WRITE_PART = 500  # photos written at a time while a large folder is read
LOOK_ORDER = 5_000  # photos put in order at a time for the photo agent
FIND_LIMIT = 500  # most photos one search returns
EARTH_RADIUS_KM = 6371.0
KM_PER_DEGREE = 111.2  # about, for the bounding box only; the exact distance is checked after it
LOOKED_COUNT_SECONDS = 10.0
SCAN_INTERVAL_SECONDS = 60.0  # the folder is walked at most this often; the maintenance loop calls run every round
LOCATION_DECIMALS = 2  # PRIV-P4: a stored latitude and longitude are rounded to two places (about 1 km) unless the owner opts into precise location

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, taken TEXT NOT NULL, version TEXT NOT NULL, epoch REAL NOT NULL,
    stat TEXT NOT NULL DEFAULT '', details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _photo_text(file_name: str, taken: str | None, kind: str, size_bytes: int, date_source: str, seen: str = "") -> str:
    """The one text a photo is answered and cited from: its file name, date and where that date came from, kind, size, and what it shows."""
    when = taken or "date not known"
    origin = "EXIF capture time" if date_source == "exif" else "file modified time"
    return f"Photo {file_name}. Taken {when} (from {origin}). Kind {kind}. Size {size_bytes} bytes.{seen}"


def _snapshot_date(captured: str | None, taken: str, details: dict[str, Any]) -> tuple[str, str]:
    """The date a photo is placed by and where it came from: its EXIF capture time (read as UTC, as the photo folder reads it) when that
    value parses, else the file's modified time. The label always follows the date actually used."""
    if captured and _date_source(details.get("exif_datetimeoriginal")) == "exif":
        return datetime.fromisoformat(captured).replace(tzinfo=UTC).isoformat(), "exif"
    return taken, "file_modified"


def _date_source(capture: str | None) -> str:
    """ "exif" when the stored capture time is a usable EXIF value, else "file" (the file's time is used)."""
    if not capture:
        return "file"
    try:
        datetime.strptime(capture.strip(), "%Y:%m:%d %H:%M:%S")  # noqa: DTZ007 - the same parse as _taken_at
    except ValueError:
        return "file"
    return "exif"


def details_of(raw: str) -> dict[str, Any]:
    """A stored photo's details as a dict."""
    return json.loads(raw)


def snapshot_record(source_id: str, source_type: str, kind: str, taken: str, captured: str | None, details: dict[str, str]) -> Record | None:
    """One photo as the timeline shows it, or None when it does not fit the photo record."""
    when, date_source = _snapshot_date(captured, taken, details)  # PHO-01: the date used and its source, always the same choice
    fields = {"kind": kind, "taken": when, "date_source": date_source}
    if details.get("width") and details.get("height"):
        fields["size"] = f"{details['width']}x{details['height']}"
    if details.get("content_sha256"):
        fields["content_sha256"] = details["content_sha256"]
    lat, lon = _number(details.get("latitude")), _number(details.get("longitude"))
    if lat is not None and lon is not None and math.isfinite(lat) and math.isfinite(lon):
        fields["latitude"], fields["longitude"] = f"{lat:.{LOCATION_DECIMALS}f}", f"{lon:.{LOCATION_DECIMALS}f}"  # the stored place, rounded (PRIV-P4)
    if details.get("place"):
        fields["place"] = str(details["place"])[:80]  # a place name the index holds (none is read from EXIF today)
    try:
        return Record(source_id, source_type, when, (details.get("file_name") or kind)[:120], fields)
    except RecordError:
        return None


def file_record(entry: Entry, source_type: str) -> Record | None:
    """What the index's timeline would show for this file now, read from the file itself (UC-057: match a stored file to its record)."""
    kind, taken = entry.record.fields["kind"], entry.record.fields["taken"]
    details = file_details(entry.path, kind, entry.relative)
    return snapshot_record(entry.record.record_id, source_type, kind, taken, _columns(taken, details)[3], details)


@dataclass(frozen=True)
class PhotoRef:
    """A reference to a photo: its source identifier and the digest of its version."""

    source_id: str
    version_sha256: str


@dataclass(frozen=True)
class _Held:
    """What the pages and the reading agent need from one row, worked out once for each version of the row."""

    record: Record | None
    things: tuple[str, ...]
    reading: tuple[str, str, bool] | None
    path: str = ""  # the file inside the photos folder, as the website knows it


def _held(source_id: str, source_type: str, kind: str, taken: str, version: str, captured: str | None, raw: str) -> _Held:
    details = json.loads(raw)
    seen = seen_text(details)
    return _Held(
        snapshot_record(source_id, source_type, kind, taken, captured, details),
        tuple(details["shows"].split(", ")) if "shows" in details else (),
        (hashlib.sha256(f"{version}\n{seen}".encode()).hexdigest(), taken if captured is None else captured, False) if seen else None,
        "/".join(part for part in (details.get("folder_path"), details.get("file_name")) if part),
    )


class PhotoIndex:
    """Index of the photo folder's metadata in SQLite, with search results capped at the photo result limit."""

    result_limit = FIND_LIMIT  # PRD-Q09: a search returns at most this many photos; the retrieval reports when it hit the limit

    def __init__(self, path: Path, key: str, folder: Path, source_type: str, *, access: Any, precise_location: bool = False) -> None:
        self.source_type = source_type
        self._folder = folder
        self._access = access
        self._precise_location = precise_location  # off by default: a photo's place is stored to about 1 km (PRIV-P4)
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()  # one read of the folder at a time; searches need only `_lock`
        self._to_look: tuple[str, list[str]] = ("", [])
        self._last_scan = float("-inf")
        self._counted = (float("-inf"), 0)  # when the looked-at photos were last counted, and how many
        self._scan_requested = False
        self._rows_held: dict[str, _Held] | None = None  # every row as last read, so a page does not read the whole library again
        self._rows_stale: set[str] = set()  # ids written or removed since
        self._newest_first: list[Record] | None = None
        self.every: Callable[[], float | None] = lambda: SCAN_INTERVAL_SECONDS  # the owner's update frequency; None: only when asked
        self._conn = connect(path, key)
        self._conn.isolation_level = None  # explicit transactions only
        self._conn.execute("PRAGMA secure_delete = ON")  # purged rows' pages are overwritten in the file, not merely unlinked
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._upgrade()

    def _upgrade(self) -> None:
        """An index made before details were stored gets the two columns; its rows have no stat yet, so they are read again once."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(photos)")}
        if "stat" not in columns:
            self._conn.execute("ALTER TABLE photos ADD COLUMN stat TEXT NOT NULL DEFAULT ''")
        if "details" not in columns:
            self._conn.execute("ALTER TABLE photos ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
        for column in ("size_bytes INTEGER", "latitude REAL", "longitude REAL", "captured TEXT", "haystack TEXT"):
            if column.split()[0] not in columns:
                self._conn.execute(f"ALTER TABLE photos ADD COLUMN {column}")  # the filterable fields, so a search runs in the database
        self._conn.execute("CREATE INDEX IF NOT EXISTS photos_by_time ON photos (COALESCE(captured, taken), id)")  # newest first, without a sort
        self._conn.execute("CREATE INDEX IF NOT EXISTS photos_by_place ON photos (latitude, longitude)")  # the place box is read from the index
        self._conn.execute("CREATE INDEX IF NOT EXISTS photos_by_epoch ON photos (epoch)")  # the counts below are read from indexes, not from every row
        self._conn.execute("CREATE INDEX IF NOT EXISTS photos_by_kind ON photos (kind)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS photos_looked ON photos (kind) WHERE instr(details, '\"looked\"')>0")
        self._conn.execute("UPDATE photos SET stat='' WHERE instr(details, 'content_sha256')=0")  # read again once for the content digest (UC-057)
        mode = "precise" if self._precise_location else f"rounded-{LOCATION_DECIMALS}dp"
        if self._meta("location_precision") != mode:  # rows stored under the other setting are read again once, so the stored place follows the setting
            self._conn.execute("UPDATE photos SET stat='' WHERE latitude IS NOT NULL OR longitude IS NOT NULL")
            self._set_meta("location_precision", mode)
        self._conn.execute("BEGIN")
        try:
            stale = self._conn.execute("SELECT id, taken, details FROM photos WHERE haystack IS NULL").fetchall()
            self._conn.executemany(
                "UPDATE photos SET size_bytes=?, latitude=?, longitude=?, captured=?, haystack=? WHERE id=?",
                [(*_columns(taken, json.loads(raw)), source_id) for source_id, taken, raw in stale],
            )
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        """Close the index database."""
        with self._lock:
            self._conn.close()

    def _meta(self, key: str, default: str = "") -> str:
        row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _set_meta(self, key: str, value: str) -> None:
        self._conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def _scan_entries(self, entries: list[Entry], known: dict[str, tuple[Any, str]], yield_to: Any) -> tuple[list[tuple[Any, ...]], set[str]] | None:
        """New or changed photos, and every photo id present in the folder. None when a foreground request asks the run to stop: the photos read so far
        are kept, so the next run goes on from there. A large library is written in parts for the same reason."""
        changed: list[tuple[Any, ...]] = []
        present: set[str] = set()
        for entry in entries:
            if yield_to is not None and yield_to():  # a foreground request (or memory pressure) wins: nothing is written, the scan is asked again later
                self._scan_requested = True
                self._write_part(changed)
                return None
            record = entry.record
            kind, taken = record.fields["kind"], record.fields["taken"]
            version = hashlib.sha256(f"{record.record_id}|{kind}|{taken}".encode()).hexdigest()
            present.add(record.record_id)
            if known.get(record.record_id) == (entry.stat_key, version):
                continue  # same file (size and modified time) as last time: its stored details stand
            changed.append(self._changed_row(entry, kind, taken, version))
            if len(changed) % WRITE_PART == 0:
                self._write_part(changed[-WRITE_PART:])
        return changed, present

    def _write_part(self, changed: list[tuple[Any, ...]]) -> None:
        """Keep part of a scan. It removes nothing and does not count as a finished scan."""
        with self._lock:
            if changed and self._access.permitted(self.source_type):
                self._write_scan(changed, [], "running")

    def _changed_row(self, entry: Entry, kind: str, taken: str, version: str) -> tuple[Any, ...]:
        details = file_details(entry.path, kind, entry.relative)  # read only for new or changed files
        if not self._precise_location:
            details = coarse_location(details)  # PRIV-P4: the stored place is rounded before anything is written
        return (
            entry.record.record_id,
            kind,
            taken,
            version,
            _epoch(taken),
            entry.stat_key,
            json.dumps(details, sort_keys=True),
            *_columns(taken, details),
        )

    def _write_scan(self, changed: list[tuple[Any, ...]], gone: list[tuple[str]], state: str) -> None:
        self._conn.execute("BEGIN")
        try:
            self._conn.executemany(
                "INSERT OR REPLACE INTO photos (id, kind, taken, version, epoch, stat, details, size_bytes, latitude, longitude, captured, haystack) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                changed,
            )
            self._conn.executemany("DELETE FROM photos WHERE id=?", gone)
            self._set_meta("scan_state", state)
            self._set_meta("paused", "")  # a finished scan is no longer paused: the pause reason is cleared, not shown after a resumed scan
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._rows_stale.update(row[0] for row in changed)
        self._rows_stale.update(row[0] for row in gone)

    def refresh(self) -> dict[str, _Held]:
        """Every row as the pages need it: all read the first time, later only the rows written since. The maintenance loop calls it too, so a page
        seldom waits for the first read."""
        select = "SELECT id, kind, taken, version, captured, details FROM photos"
        with self._lock:
            held = self._rows_held
            if held is None:
                held = self._rows_held = {row[0]: _held(row[0], self.source_type, *row[1:]) for row in self._conn.execute(select)}
                self._rows_stale.clear()
                self._newest_first = None
            elif self._rows_stale:
                stale = list(self._rows_stale)
                found: dict[str, _Held] = {}
                for start in range(0, len(stale), WRITE_PART):
                    part = stale[start : start + WRITE_PART]
                    marks = ",".join("?" * len(part))
                    for row in self._conn.execute(f"{select} WHERE id IN ({marks})", part):  # nosec B608 - only placeholders are built
                        found[row[0]] = _held(row[0], self.source_type, *row[1:])
                for source_id in stale:
                    before, now = held.pop(source_id, None), found.get(source_id)
                    if now is not None:
                        held[source_id] = now
                    if (before and before.record) != (now and now.record):  # what a photo shows does not move it on the timeline
                        self._newest_first = None
                self._rows_stale.clear()
            return held

    def run(self, _batch: int = 10, *, yield_to: Any = None) -> dict[str, Any]:
        """Bring the rows up to date with the folder, if the owner's grant is current. Unchanged photos are kept as they are;
        only new or changed photos are written, and photos no longer in the folder are removed. The folder is read without holding the index, so
        the photos stay searchable meanwhile, and the grant is checked again just before anything is written."""
        if not self._access.permitted(self.source_type):
            return {}
        now = time.monotonic()
        every = self.every()
        if not self._scan_requested and (every is None or now - self._last_scan < every):
            return {}  # walked recently, or updated only when asked: nothing to do until then
        with self._run_lock:
            self._scan_requested = False
            self._last_scan = now
            with self._lock:
                rows = self._conn.execute("SELECT id, stat, version, taken FROM photos").fetchall()
            known = {i: (stat, version) for i, stat, version, _taken in rows}
            entries = read_entries(self._folder, {i: (stat, taken) for i, stat, _version, taken in rows})
            truncated = len(entries) >= MAX_FILES  # the folder was cut at the read bound: photos beyond it were not seen, so none is removed
            scanned = self._scan_entries(entries, known, yield_to)
            if scanned is None:
                self._scan_requested = True  # it gave way to a question: it goes on in the next round, not at the next interval
                return {}
            changed, present = scanned
            return self._finish_scan(known, changed, present, truncated=truncated)

    def _finish_scan(self, known: dict[str, tuple[Any, str]], changed: list[tuple[Any, ...]], present: set[str], *, truncated: bool) -> dict[str, Any]:
        state = "truncated" if truncated else "done"
        with self._lock:
            if not self._access.permitted(self.source_type):  # revoked while the folder was read: write nothing
                return {}
            gone = [] if truncated else [(i,) for i in known if i not in present]
            if not changed and not gone:
                self._set_meta("scan_state", state)
                self._set_meta("paused", "")
                return {"indexed": 0, "removed": 0}
            self._write_scan(changed, gone, state)
        return {"indexed": len(changed), "removed": len(gone)}

    def not_looked_at(self, tried: str = "", marks: Sequence[str] = ('"looked"',)) -> tuple[str, str, dict[str, str], Path] | None:
        """The newest photo nobody has looked at as it is now: (id, file state, details, path). A changed file is a new row, so it is looked at
        again. With `tried`, photos already looked up in that earlier index are passed over. `marks` name what a photo must have been looked at for."""
        waiting = f"kind='photo' AND ({' OR '.join('instr(details, ?)=0' for _ in marks)}) AND (?='' OR instr(details, ?)=0)"
        asked, order = (*marks, tried, tried), "|".join((tried, *marks))
        with self._lock:
            row = None
            while row is None:
                if self._to_look[0] != order or not self._to_look[1]:  # the order is worked out once for many photos, not again for each one
                    ids = self._conn.execute(
                        f"SELECT id FROM photos WHERE {waiting} ORDER BY COALESCE(captured, taken) DESC, id LIMIT {LOOK_ORDER}",  # nosec B608 - fixed SQL
                        asked,
                    ).fetchall()
                    self._to_look = (order, [str(r[0]) for r in reversed(ids)])
                    if not ids:
                        break
                row = self._conn.execute(f"SELECT id, stat, details FROM photos WHERE id=? AND {waiting}", (self._to_look[1][-1], *asked)).fetchone()  # nosec B608
                if row is None:
                    self._to_look[1].pop()  # looked at, changed or gone since
        if row is None:
            return None
        details = json.loads(row[2])
        return row[0], row[1], details, self._folder / details.get("folder_path", "") / details.get("file_name", "")

    @property
    def folder(self) -> Path:
        """The photos folder this index was made from."""
        return self._folder

    def keep_seen(self, source_id: str, stat: str, seen: dict[str, str]) -> None:
        """Keep what a photo shows with its details (with "looked" it is not looked at again), only while the file is still the one that was looked at and the grant stands."""
        with self._lock:
            row = self._conn.execute("SELECT taken, details FROM photos WHERE id=? AND stat=?", (source_id, stat)).fetchone()
            if row is None or not self._access.permitted(self.source_type):
                return
            details = {**json.loads(row[1]), **{name: value for name, value in seen.items() if value}}
            self._conn.execute(
                "UPDATE photos SET details=?, haystack=? WHERE id=?",
                (json.dumps(details, sort_keys=True), _columns(row[0], details)[4] + seen_text(details).lower(), source_id),
            )
            self._rows_stale.add(source_id)

    def shown(self, limit: int = 12) -> list[tuple[str, int]]:
        """The things most photos show, with how many photos show each."""
        with self._lock:
            return Counter(thing for row in self.refresh().values() for thing in row.things).most_common(limit)

    def groups(self) -> list[dict[str, Any]]:
        """The photos grouped by what they show (grouping.py), from the rows already held: no file is read. [] while not permitted."""
        with self._lock:
            if not self._access.permitted(self.source_type):
                return []
            return photo_groups(
                (row.path, row.record.fields["taken"], row.things)
                for row in self.refresh().values()
                if row.record is not None and row.record.fields["kind"] != "video" and row.path
            )

    def looked(self) -> int:
        """How many photos have been looked at; counted at most every ten seconds, for the status bar."""
        with self._lock:
            if time.monotonic() - self._counted[0] >= LOOKED_COUNT_SECONDS:
                self._counted = (
                    time.monotonic(),
                    self._conn.execute("SELECT count(*) FROM photos WHERE kind='photo' AND instr(details, '\"looked\"')>0").fetchone()[0],
                )
            return self._counted[1]

    def waiting(self) -> int:
        """Photos not yet looked at."""
        with self._lock:
            return max(0, self._conn.execute("SELECT count(*) FROM photos WHERE kind='photo'").fetchone()[0] - self.looked())

    def coverage(self) -> dict[str, Any]:
        """Summarise how much of the photo folder is indexed, with the newest photo and whether the scan is done."""
        with self._lock:
            total, newest = self._conn.execute("SELECT count(*), max(epoch) FROM photos").fetchone()
            done = self._meta("scan_state") == "done"
            paused = self._meta("paused") or None
        return {
            "total": total,
            "searched": total,
            "pending": 0,
            "unsupported": 0,
            "failed": 0,
            "missing_timestamps": 0,
            "reasons": {},
            "failed_reasons": {},
            "scan_complete": done,
            "paused": paused,
            "arrivals_queued": 0,
            "newest_ts": None if newest is None else float(newest),
            "complete": done and paused is None,
        }

    def get(self, source_id: str) -> PhotoRef | None:
        """Return the reference for a photo by its source identifier, or None if it is not indexed."""
        with self._lock:
            row = self._conn.execute("SELECT id, version FROM photos WHERE id=?", (source_id,)).fetchone()
        return None if row is None else PhotoRef(row[0], row[1])

    def details(self, source_id: str) -> dict[str, str] | None:
        """Every detail stored for one photo: file facts and EXIF tags, as text."""
        with self._lock:
            row = self._conn.execute("SELECT details FROM photos WHERE id=?", (source_id,)).fetchone()
        return None if row is None else json.loads(row[0])

    @staticmethod
    def _filter_sql(
        kind: str | None,
        since: str | None,
        until: str | None,
        min_bytes: int | None,
        max_bytes: int | None,
        near: tuple[float, float, float] | None,
        words: Sequence[str],
    ) -> tuple[list[str], list[Any]]:
        """The WHERE clauses and their values, in the order the filters are given."""
        pairs = [
            ("kind=?", kind),
            ("size_bytes>=?", min_bytes),
            ("size_bytes<=?", max_bytes),
            ("COALESCE(captured, taken)>=?", since),
            ("COALESCE(captured, taken)<=?", until),
        ]
        clauses = [clause for clause, value in pairs if value is not None]
        args: list[Any] = [value for _, value in pairs if value is not None]
        if near is not None:  # a bounding box first; the exact distance is checked below
            lat0, lon0, radius = near
            dlat = radius / KM_PER_DEGREE
            dlon = radius / (KM_PER_DEGREE * max(math.cos(math.radians(lat0)), 1e-6))
            clauses.append("latitude BETWEEN ? AND ? AND longitude BETWEEN ? AND ?")
            args.extend([lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon])
        for word in words:  # every word must appear in the photo's details, case-insensitively
            clauses.append("instr(haystack, ?) > 0")
            args.append(word.lower())
        return clauses, args

    def find(  # noqa: PLR0913 - one keyword per filter the owner can set
        self,
        *,
        kind: str | None = None,
        since: str | None = None,
        until: str | None = None,
        min_bytes: int | None = None,
        max_bytes: int | None = None,
        near: tuple[float, float, float] | None = None,
        words: Sequence[str] = (),
        limit: int = FIND_LIMIT,
    ) -> list[dict[str, Any]]:
        """Photos that match every filter given, newest first. Time is when the photo was taken (its EXIF capture time when it has one,
        else the file's modified time). Size is the file's size in bytes. Location is (latitude, longitude, radius in km) and needs GPS in the file.
        Each result carries its file name, time, size and location, so a result can be shown without reading the file again."""
        clauses, args = self._filter_sql(kind, since, until, min_bytes, max_bytes, near, words)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        order = " ORDER BY COALESCE(captured, taken) DESC, id DESC"
        # without a distance filter the database keeps only the newest `limit` rows; with one, the exact check comes first
        tail, tail_args = ("", []) if near is not None else (" LIMIT ?", [limit])
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, kind, COALESCE(captured, taken), size_bytes, latitude, longitude, details FROM photos" + where + order + tail,  # nosec B608 - fixed clauses; values are bound
                [*args, *tail_args],
            ).fetchall()
        found = []
        for source_id, row_kind, when, size, lat, lon, raw in rows:
            if near is not None and (lat is None or _km(lat, lon, near[0], near[1]) > near[2]):
                continue
            found.append(_found_row(source_id, row_kind, when, size, lat, lon, raw))
            if len(found) >= limit:
                break
        return found

    def metadata_snapshot(self) -> list[Record]:
        """The timeline's view of the index (PHO-03): each photo's kind, time and pixel size as a photo record. The EXIF capture time is used
        when it carries a zone; one without a zone cannot be placed in a UTC month, so the file's time stands for it."""
        with self._lock:
            held = self.refresh()
            if self._newest_first is None:
                found = [row.record for row in held.values() if row.record is not None]  # a row that does not fit is left out, never shown half-formed
                # newest first, so a snapshot cut at its input limit keeps the newest photos, not whichever rows the table returned first
                found.sort(key=lambda record: (_moment(record.fields["taken"]), record.record_id), reverse=True)
                self._newest_first = found
            return list(self._newest_first)

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:
        """UC-L24 / PHO-02 for Ask: a photo whose file name or recorded details contain every word is one passage, its text the photo's
        name, date, kind and size. The citation is the whole text (span only), checked against the same stored text by `stored_source`."""
        words = [word for word in query.lower().split() if word]
        if source_type != self.source_type or not words:
            return []
        return [
            {
                "evidence": {
                    "source_id": row["source_id"],
                    "source_type": self.source_type,
                    "version_sha256": sha256_text(text),
                    "locator": {"kind": "span_only"},
                    "span": {"start": 0, "end": len(text)},
                },
                "text": text,
            }
            for row in self.find(words=words)
            for text in (_photo_text(row["file_name"], row["taken"], row["kind"], row["size_bytes"], row["date_source"], row["seen"]),)
        ]

    def stored_source(self, source_id: str) -> StoredSource | None:
        """The stored text a photo citation is checked against: the same text `search` returns for that photo, or None if it is not indexed."""
        with self._lock:
            row = self._conn.execute("SELECT id, kind, COALESCE(captured, taken), size_bytes, details FROM photos WHERE id=?", (source_id,)).fetchone()
        if row is None:
            return None
        details = json.loads(row[4])
        name = details.get("file_name", "")
        text = _photo_text(name, row[2], row[1], row[3] or 0, _date_source(details.get("exif_datetimeoriginal")), seen_text(details))
        return StoredSource(source_id, self.source_type, text, title=name)

    def fingerprints(self) -> dict[str, tuple[str, str | None]] | None:
        """Watching for changes is not used for photos: the index is rebuilt by run."""
        return None

    def reading_items(self) -> dict[str, tuple[str, str | None, bool]] | None:
        """The photos something was seen in, for the ledger: id -> (version of the file and of what was seen, time taken, False)."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            return {source_id: row.reading for source_id, row in self.refresh().items() if row.reading is not None}

    def request_scan(self) -> None:
        """Ask for a scan at the next round, without waiting for the interval (the owner's 'index now')."""
        self._scan_requested = True

    def scan(self, *, yield_to: Any = None) -> bool:
        """The shared maintenance loop asks every non-document index to scan before its run. The folder walk itself happens in run (which
        keeps its own interval and yields to foreground work), so the scan is only requested here: nothing is read twice in one round."""
        self.request_scan()
        return True

    def pause_growth(self, reason: str) -> None:
        """Pause indexing growth and record the reason."""
        with self._lock:
            self._set_meta("paused", reason)

    def rebuild_state(self) -> str:
        """Return the index rebuild state, which this build always reports as idle."""
        return "idle"

    def purge(self) -> None:
        """Remove everything derived from the folder (on revocation)."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.execute("DELETE FROM photos")
                self._conn.execute("DELETE FROM meta")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._rows_held, self._newest_first = None, None  # nothing of a revoked folder stays in memory
            self._rows_stale.clear()
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # the WAL's copies of the purged pages go to the file and the WAL is reset


def coarse_location(details: dict[str, str]) -> dict[str, str]:
    """The details with latitude and longitude rounded to LOCATION_DECIMALS places (about 1 km). A value that is not a finite number is cleared."""
    out = dict(details)
    for name in ("latitude", "longitude"):
        if name in out:
            value = _number(out[name])
            out[name] = f"{round(value, LOCATION_DECIMALS):.{LOCATION_DECIMALS}f}" if value is not None and math.isfinite(value) else ""
    return out


def _columns(taken: str, details: dict[str, str]) -> tuple[int, float | None, float | None, str | None, str]:
    """The filterable fields of a photo: size, latitude, longitude, capture time (ISO, as written), and every detail's text in lower case."""
    size = int(details.get("size_bytes", "0") or 0)
    lat = _number(details.get("latitude"))
    lon = _number(details.get("longitude"))
    captured = _taken_at(details.get("exif_datetimeoriginal"), taken)
    haystack = " ".join(details.values()).lower()
    return size, lat, lon, captured, haystack


def _number(text: str | None) -> float | None:
    try:
        return None if text is None else float(text)
    except ValueError:
        return None


def _taken_at(capture: str | None, file_time: str) -> str:
    """The EXIF capture time (YYYY:MM:DD HH:MM:SS, no zone) as an ISO time, else the file's time."""
    if capture:
        try:
            return datetime.strptime(capture.strip(), "%Y:%m:%d %H:%M:%S").isoformat()  # noqa: DTZ007 - EXIF capture times carry no zone; compared as written
        except ValueError:
            pass
    return file_time


def _moment(stamp: str) -> datetime:
    """A stored time as an aware moment for ordering; a value that does not parse sorts oldest."""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _epoch(stamp: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(stamp).timestamp()


def _found_row(source_id: Any, row_kind: str, when: Any, size: Any, lat: Any, lon: Any, raw: Any) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "kind": row_kind,
        "taken": when,
        "file_name": details_of(raw).get("file_name", ""),
        "seen": seen_text(details_of(raw)),
        "date_source": _date_source(details_of(raw).get("exif_datetimeoriginal")),
        "size_bytes": size or 0,
        "latitude": lat,
        "longitude": lon,
    }
