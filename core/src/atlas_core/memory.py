"""Governed memory (UC-006, UC-028, UC-L20; MEMORY_PRIVACY_KNOWLEDGE.md sections 3, 4 and 7): facts the owner asked Atlas to remember, each with its provenance,
confidence, times and optional expiry, and every correction kept as an auditable prior version.

An encrypted store of its own (its own file and key), separate from the source indexes: a memory is a derived record that links back to its evidence (a source id
and location) or says that it is the owner's own statement; it never replaces the source.

* **Provenance.** `owner_statement` (the owner said it), `owner_correction` (the owner corrected an earlier value) or `source` (it cites a source the Core holds;
  the source id must resolve when the memory is made).
* **Correction.** A correction names the version it was made against (a stale version is a conflict). The prior value, its provenance and confidence are kept as
  a version in the history; the corrected value is the current one, confirmed by the owner, and it is the only value search and listing return as current.
* **Expiry.** A memory may carry an expiry time. Once it has passed the memory is never returned, and it is deleted for good (with its history) at the next
  operation or background tick, with a content-free deletion receipt (`expired`).
* **Deletion.** Removes the memory row and every prior version of it from the store. The file is opened with `secure_delete` (freed space is overwritten) and the
  write-ahead log is checkpointed and truncated after every deletion, so the deleted text does not linger in the file. A content-free receipt (id, time,
  number of versions removed, reason) is kept as the audit of the deletion. memory.db is not part of a backup (backup.DB_FILES), so no residual copy exists.
* **Source access.** A memory and its history are withheld while any cited source is unavailable or disallowed. Explicit deletion remains available by ID.
* **Nothing is logged.** No method here logs anything; the API logs only codes and statuses. Errors carry a code, never content.
"""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kit.db import connect

from .errors import CoreError

SCHEMA_VERSION = 1
MAX_TEXT = 2000
MAX_LISTED = 200
FIRST_PRINTABLE = 0x20  # the control characters below a space are refused (one line, no hidden breaks)
CONFIDENCE = ("confirmed", "likely", "uncertain")
OWNER_KINDS = ("owner_statement", "owner_correction")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (memory_id TEXT PRIMARY KEY, text TEXT NOT NULL, provenance TEXT NOT NULL, confidence TEXT NOT NULL, version INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, expires_at TEXT);
CREATE TABLE IF NOT EXISTS memory_versions (memory_id TEXT NOT NULL, version INTEGER NOT NULL, text TEXT NOT NULL, provenance TEXT NOT NULL, confidence TEXT NOT NULL,
  replaced_at TEXT NOT NULL, PRIMARY KEY (memory_id, version));
CREATE TABLE IF NOT EXISTS deletions (seq INTEGER PRIMARY KEY AUTOINCREMENT, memory_id TEXT NOT NULL, deleted_at TEXT NOT NULL, versions_removed INTEGER NOT NULL,
  reason TEXT NOT NULL);
"""


def _now() -> datetime:
    return datetime.now(UTC)


def _when(text: str) -> datetime:
    """An ISO 8601 time WITH its offset; a time without one is refused (an expiry must not depend on the machine's zone)."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise CoreError("invalid_request") from None
    if moment.tzinfo is None:
        raise CoreError("invalid_request")
    return moment


def _clean(text: str) -> str:
    if not text.strip() or len(text) > MAX_TEXT or any(ord(ch) < FIRST_PRINTABLE for ch in text):
        raise CoreError("invalid_request")
    return text.strip()


def matches(text: str, query: str) -> bool:
    """Deterministic: every word of the query appears in the text, ignoring case. An empty query matches everything."""
    folded = text.casefold()
    return all(word in folded for word in query.casefold().split())


class MemoryStore:
    def __init__(self, path: Path, key: str | None, clock: Callable[[], datetime] = _now, known_source: Callable[[str], bool] | None = None) -> None:
        self._clock, self._lock = clock, threading.RLock()
        self._known_source = known_source or (lambda _source_id: False)  # no evidence store: a memory cannot cite a source
        self._conn = connect(path, key)
        self._conn.isolation_level = None
        self._cleanup_pending = True  # a previous process may have committed a deletion before it could truncate the WAL
        with self._lock:
            if self._conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:  # refuse BEFORE any DDL: an older app must not alter a newer store
                self._conn.close()
                raise CoreError("conflict")
            self._conn.execute("PRAGMA secure_delete = ON")  # deleted rows are overwritten in the file, not only unlinked
            self._conn.executescript(_SCHEMA)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self._conn.close()

    # -- reading ----------------------------------------------------------------------------------------------------------------------------
    def _history(self, memory_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT version, text, provenance, confidence, replaced_at FROM memory_versions WHERE memory_id=? ORDER BY version", (memory_id,)
        ).fetchall()
        return [
            {
                "version": r["version"],
                "text": r["text"],
                "provenance": json.loads(r["provenance"]),
                "confidence": r["confidence"],
                "replaced_at": r["replaced_at"],
            }
            for r in rows
        ]

    def _view(self, row: Any) -> dict[str, Any]:
        return {
            "memory_id": row["memory_id"],
            "text": row["text"],
            "provenance": json.loads(row["provenance"]),
            "confidence": row["confidence"],
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "expires_at": row["expires_at"],
            "history": self._history(row["memory_id"]),
        }

    @staticmethod
    def _cited_sources(view: dict[str, Any]) -> set[str]:
        return {record["provenance"]["source_id"] for record in (view, *view["history"]) if record["provenance"]["kind"] == "source"}

    def _visible_view(self, row: Any) -> dict[str, Any]:
        view = self._view(row)
        if not all(self._known_source(source_id) for source_id in self._cited_sources(view)):
            raise CoreError("not_found")
        return view

    def _current(self, memory_id: str) -> Any:
        """The memory, unless it does not exist or has expired (an expired memory is treated as gone, and is removed by the sweep)."""
        row = self._conn.execute("SELECT * FROM memories WHERE memory_id=?", (memory_id,)).fetchone()
        if row is None or (row["expires_at"] is not None and _when(row["expires_at"]) <= self._clock()):
            raise CoreError("not_found")
        return row

    def get(self, memory_id: str) -> dict[str, Any]:
        with self._lock:
            self._sweep()
            return self._visible_view(self._current(memory_id))

    def search(self, query: str = "", source_id: str | None = None) -> dict[str, Any]:
        """The current (not expired, not deleted) memories whose current text matches every word of `query`, newest change first. With `source_id`, only memories
        whose current provenance or any prior version cites that source (a privacy request: find what was derived from it)."""
        with self._lock:
            self._sweep()
            rows = self._conn.execute("SELECT * FROM memories ORDER BY updated_at DESC, memory_id").fetchall()
            found = []
            for row in rows:
                if not matches(row["text"], query):
                    continue
                view = self._view(row)
                cited = self._cited_sources(view)
                if (source_id is None or source_id in cited) and all(self._known_source(item) for item in cited):
                    found.append(view)
        return {"items": found[:MAX_LISTED], "truncated": len(found) > MAX_LISTED}

    def deletions(self) -> dict[str, Any]:
        """The content-free audit of every deletion: id, time, how many versions were removed and why. Newest first."""
        with self._lock:
            self._sweep()
            rows = self._conn.execute(
                "SELECT memory_id, deleted_at, versions_removed, reason FROM deletions ORDER BY seq DESC LIMIT ?", (MAX_LISTED + 1,)
            ).fetchall()
        items = [dict(r) for r in rows]
        return {"items": items[:MAX_LISTED], "truncated": len(items) > MAX_LISTED}

    # -- writing ----------------------------------------------------------------------------------------------------------------------------
    def _expiry(self, expires_at: str | None) -> str | None:
        if expires_at is None:
            return None
        moment = _when(expires_at)
        if moment <= self._clock():
            raise CoreError("invalid_request")  # an expiry in the past is a deletion: the owner asks for that directly
        return moment.astimezone(UTC).isoformat()

    def remember(self, text: str, *, confidence: str = "confirmed", source: dict[str, str] | None = None, expires_at: str | None = None) -> dict[str, Any]:
        """A new memory. Without a source it is the owner's own statement; with one it cites that source, which must exist in the Core's evidence store now."""
        text = _clean(text)
        if confidence not in CONFIDENCE:
            raise CoreError("invalid_request")
        if source is None:
            provenance: dict[str, str] = {"kind": "owner_statement"}
        else:
            if not self._known_source(source["source_id"]):
                raise CoreError("not_found")
            provenance = {"kind": "source", "source_id": source["source_id"], **({"location": source["location"]} if source.get("location") else {})}
        with self._lock:
            self._sweep()
            expiry, at = self._expiry(expires_at), self._clock().isoformat()
            memory_id = "mem-" + secrets.token_hex(8)
            self._conn.execute(
                "INSERT INTO memories (memory_id, text, provenance, confidence, version, created_at, updated_at, expires_at) VALUES (?,?,?,?,1,?,?,?)",
                (memory_id, text, json.dumps(provenance, sort_keys=True), confidence, at, at, expiry),
            )
            return self._visible_view(self._current(memory_id))

    def correct(self, memory_id: str, expected_version: int, text: str) -> dict[str, Any]:
        """The owner's correction: the prior value, provenance and confidence become a version in the history (never rewritten), and the corrected value is
        current, owner-confirmed, with `owner_correction` provenance. A stale version is a conflict; the same text again is a conflict (nothing to correct)."""
        text = _clean(text)
        with self._lock:
            self._sweep()
            row = self._current(memory_id)
            self._visible_view(row)
            if row["version"] != expected_version or row["text"] == text:
                raise CoreError("conflict")
            at = self._clock().isoformat()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO memory_versions (memory_id, version, text, provenance, confidence, replaced_at) VALUES (?,?,?,?,?,?)",
                    (memory_id, row["version"], row["text"], row["provenance"], row["confidence"], at),
                )
                self._conn.execute(
                    "UPDATE memories SET text=?, provenance=?, confidence='confirmed', version=?, updated_at=? WHERE memory_id=?",
                    (text, json.dumps({"kind": "owner_correction"}, sort_keys=True), row["version"] + 1, at, memory_id),
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return self._visible_view(self._current(memory_id))

    def set_expiry(self, memory_id: str, expected_version: int, expires_at: str | None) -> dict[str, Any]:
        """Set (or, with None, clear) when the memory expires. It is not a correction: the value and version stay as they are."""
        with self._lock:
            self._sweep()
            row = self._current(memory_id)
            self._visible_view(row)
            if row["version"] != expected_version:
                raise CoreError("conflict")
            expiry = self._expiry(expires_at)
            self._conn.execute("UPDATE memories SET expires_at=?, updated_at=? WHERE memory_id=?", (expiry, self._clock().isoformat(), memory_id))
            return self._visible_view(self._current(memory_id))

    def delete(self, memory_ids: Iterable[str], reason: str = "owner_request") -> dict[str, Any]:
        """Delete these memories and their history in one transaction. Return a receipt only after SQLite confirms WAL cleanup. Report an absent ID
        as not found."""
        with self._lock:
            self._sweep()
            receipt = self._remove(list(dict.fromkeys(memory_ids)), reason)
            self._compact_deleted_pages()
            if self._cleanup_pending:
                raise CoreError("timeout")  # the row is gone, but SQLite has not yet confirmed the local WAL copy is gone
            return {**receipt, "residual_copies": "none"}

    def _remove(self, memory_ids: list[str], reason: str) -> dict[str, Any]:
        at = self._clock().isoformat()
        deleted, missing, versions = [], [], 0
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            for memory_id in memory_ids:
                if self._conn.execute("SELECT 1 FROM memories WHERE memory_id=?", (memory_id,)).fetchone() is None:
                    missing.append(memory_id)
                    continue
                prior = self._conn.execute("DELETE FROM memory_versions WHERE memory_id=?", (memory_id,)).rowcount
                self._conn.execute("DELETE FROM memories WHERE memory_id=?", (memory_id,))
                self._conn.execute(
                    "INSERT INTO deletions (memory_id, deleted_at, versions_removed, reason) VALUES (?,?,?,?)", (memory_id, at, prior + 1, reason)
                )
                deleted.append(memory_id)
                versions += prior + 1
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        if deleted:
            self._cleanup_pending = True
        return {"deleted": deleted, "not_found": missing, "deleted_at": at, "versions_removed": versions}

    def _compact_deleted_pages(self) -> None:
        if not self._cleanup_pending:
            return
        timeout = self._conn.execute("PRAGMA busy_timeout").fetchone()[0]
        try:
            self._conn.execute("PRAGMA busy_timeout = 0")  # a reader must not stall the Core's maintenance thread
            busy, _, _ = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            self._cleanup_pending = bool(busy)
        finally:
            self._conn.execute(f"PRAGMA busy_timeout = {timeout:d}")

    def _sweep(self) -> list[str]:
        """Delete every memory whose expiry has passed (with its history), each with an `expired` receipt."""
        now = self._clock()
        due = [
            r["memory_id"]
            for r in self._conn.execute("SELECT memory_id, expires_at FROM memories WHERE expires_at IS NOT NULL").fetchall()
            if _when(r["expires_at"]) <= now
        ]
        if due:
            self._remove(due, "expired")
        self._compact_deleted_pages()
        return due

    def purge_expired(self) -> list[str]:
        """Run by the Core's background tick: expired memories are deleted even if nobody reads memory."""
        with self._lock:
            return self._sweep()
