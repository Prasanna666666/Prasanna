"""The photos index: the owner's photos folder with every detail each file holds (file facts and EXIF), in an encrypted store.

It has the same shape the Core expects from an index (coverage, get, search, fingerprints, run, purge, pause_growth, rebuild_state,
close), so the shared loops and the revocation purge work on it. Each run rebuilds the rows from the folder in one transaction, so an
unchanged folder gives the same index and a removed file leaves it. Photo content search is not part of this index (PHO-04 is Blocked).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kit.db import connect

from .photo_folder import file_details, read_entries

SCAN_INTERVAL_SECONDS = 60.0  # the folder is walked at most this often; the maintenance loop calls run every round

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, taken TEXT NOT NULL, version TEXT NOT NULL, epoch REAL NOT NULL,
    stat TEXT NOT NULL DEFAULT '', details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class PhotoRef:
    source_id: str
    version_sha256: str


class PhotoIndex:
    def __init__(self, path: Path, key: str, folder: Path, source_type: str, *, access: Any) -> None:
        self.source_type = source_type
        self._folder = folder
        self._access = access
        self._lock = threading.RLock()
        self._last_scan = float("-inf")
        self._scan_requested = False
        self._conn = connect(path, key)
        self._conn.isolation_level = None  # explicit transactions only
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

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _meta(self, key: str, default: str = "") -> str:
        row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _set_meta(self, key: str, value: str) -> None:
        self._conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def run(self, _batch: int = 10, *, yield_to: Any = None) -> dict[str, Any]:
        """Bring the rows up to date with the folder, if the owner's grant is current. Unchanged photos are kept as they are;
        only new or changed photos are written, and photos no longer in the folder are removed. The whole run holds the index
        lock, and the grant is checked again just before anything is written, so a revocation and purge cannot be undone by a run in flight."""
        if not self._access.permitted(self.source_type):
            return {}
        now = time.monotonic()
        if not self._scan_requested and now - self._last_scan < SCAN_INTERVAL_SECONDS:
            return {}  # walked recently: nothing to do until the interval passes or a scan is requested
        with self._lock:
            self._scan_requested = False
            self._last_scan = now
            known = {i: (stat, version) for i, stat, version in self._conn.execute("SELECT id, stat, version FROM photos")}
            changed, present = [], set()
            for entry in read_entries(self._folder):
                record = entry.record
                kind, taken = record.fields["kind"], record.fields["taken"]
                version = hashlib.sha256(f"{record.record_id}|{kind}|{taken}".encode()).hexdigest()
                present.add(record.record_id)
                if known.get(record.record_id) == (entry.stat_key, version):
                    continue  # same file (size and modified time) as last time: its stored details stand
                details = file_details(entry.path, kind, entry.relative)  # read only for new or changed files
                changed.append((record.record_id, kind, taken, version, _epoch(taken), entry.stat_key, json.dumps(details, sort_keys=True)))
            if not self._access.permitted(self.source_type):  # revoked while the folder was read: write nothing
                return {}
            gone = [(i,) for i in known if i not in present]
            if not changed and not gone:
                self._set_meta("scan_state", "done")
                return {"indexed": 0, "removed": 0}
            self._conn.execute("BEGIN")
            try:
                self._conn.executemany("INSERT OR REPLACE INTO photos (id, kind, taken, version, epoch, stat, details) VALUES (?, ?, ?, ?, ?, ?, ?)", changed)
                self._conn.executemany("DELETE FROM photos WHERE id=?", gone)
                self._set_meta("scan_state", "done")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return {"indexed": len(changed), "removed": len(gone)}

    def coverage(self) -> dict[str, Any]:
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
        with self._lock:
            row = self._conn.execute("SELECT id, version FROM photos WHERE id=?", (source_id,)).fetchone()
        return None if row is None else PhotoRef(row[0], row[1])

    def details(self, source_id: str) -> dict[str, str] | None:
        """Every detail stored for one photo: file facts and EXIF tags, as text."""
        with self._lock:
            row = self._conn.execute("SELECT details FROM photos WHERE id=?", (source_id,)).fetchone()
        return None if row is None else json.loads(row[0])

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:
        """Photo content search is not part of this index: nothing is returned."""
        return []

    def fingerprints(self) -> dict[str, tuple[str, str | None]] | None:
        """Watching for changes is not used for photos: the index is rebuilt by run."""
        return None

    def request_scan(self) -> None:
        """Ask for a scan at the next round, without waiting for the interval (the owner's 'index now')."""
        self._scan_requested = True

    def pause_growth(self, reason: str) -> None:
        with self._lock:
            self._set_meta("paused", reason)

    def rebuild_state(self) -> str:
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


def _epoch(stamp: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(stamp).timestamp()
