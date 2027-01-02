"""Access log for Finance and Health reads (GDPR Art. 5(2) and Art. 30; HIPAA-style audit controls, by analogy only).

One line per read of a restricted domain: when, which domain, which route (a fixed label of the API contract) and how many items the reply carried.
A line never holds a value, a title, a description, a merchant, a record id or a question. Each line carries the digest of the line before it, so
an edit, reorder or truncation of the middle of the file is found by `verify`. The file is owner-only (mode 0600), appended and fsynced per line.

The read path fails closed: when the log cannot be appended, the read is not served (see `ReadAuditFile.record`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
_DOMAIN = re.compile(r"[a-z]{1,32}\Z")
_ROUTE = re.compile(r"[A-Za-z]{1,64}\Z")
MAX_COUNT = 10_000_000
_FIELDS = ("seq", "at", "domain", "route", "count", "prev", "digest")


class ReadAuditError(ValueError):
    """The log is missing, damaged or refuses an entry. Carries a code, never a value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _digest(prev: str, seq: int, at: str, domain: str, route: str, count: int) -> str:
    return hashlib.sha256("|".join((prev, str(seq), at, domain, route, str(count))).encode()).hexdigest()


def _owned_regular(fd: int) -> None:
    node = os.fstat(fd)
    if not stat.S_ISREG(node.st_mode) or node.st_uid != os.getuid() or node.st_nlink != 1:
        raise ReadAuditError("read_audit_not_private")


class ReadAuditFile:
    """Append-only audit file of reads, with a lock so that writes are serialised."""

    def __init__(self, path: Path, clock: Any = None) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._clock = clock

    def _lines(self) -> list[dict[str, Any]] | None:
        """Every entry, or None when the chain does not verify."""
        try:
            fd = os.open(self._path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return []
        except OSError:
            return None
        try:
            with os.fdopen(fd, "rb") as handle:
                _owned_regular(handle.fileno())
                text = handle.read().decode("utf-8")
            entries = [json.loads(line) for line in text.splitlines() if line.strip()]
        except (OSError, ValueError, ReadAuditError):
            return None
        return entries if _chain_ok(entries) else None

    def entries(self) -> list[dict[str, Any]] | None:
        """Return the audit entries as dictionaries, or None when they cannot be read."""
        with self._lock:
            return self._lines()

    def record(self, domain: str, route: str, count: int) -> None:
        """Append one read. Raises ReadAuditError (and writes nothing) for a value that is not a domain, a route label or a count."""
        if not isinstance(domain, str) or not _DOMAIN.fullmatch(domain) or not isinstance(route, str) or not _ROUTE.fullmatch(route):
            raise ReadAuditError("read_audit_invalid")
        if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= MAX_COUNT:
            raise ReadAuditError("read_audit_invalid")
        with self._lock:
            entries = self._lines()
            if entries is None:
                raise ReadAuditError("read_audit_unverified")  # fail closed: a read that cannot be logged is not served
            prev = entries[-1]["digest"] if entries else GENESIS
            seq = len(entries) + 1
            at = self._now()
            entry = {
                "seq": seq,
                "at": at,
                "domain": domain,
                "route": route,
                "count": count,
                "prev": prev,
                "digest": _digest(prev, seq, at, domain, route, count),
            }
            self._append(entry)

    def _now(self) -> str:
        return (self._clock() if self._clock is not None else datetime.now(UTC)).isoformat()

    def _append(self, entry: dict[str, Any]) -> None:
        fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "a") as handle:
            _owned_regular(handle.fileno())
            handle.write(json.dumps({key: entry[key] for key in _FIELDS}, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def _chain_ok(entries: list[dict[str, Any]]) -> bool:
    prev = GENESIS
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or set(entry) != set(_FIELDS):
            return False
        if entry["seq"] != position or entry["prev"] != prev:
            return False
        if entry["digest"] != _digest(prev, position, entry["at"], entry["domain"], entry["route"], entry["count"]):
            return False
        prev = entry["digest"]
    return True


def count_of(reply: dict[str, Any]) -> int:
    """The items a restricted reply carries: every list in it, plus one for a single record. Denied or empty replies count 0."""
    items = sum(len(value) for value in reply.values() if isinstance(value, list))
    return items + (1 if "record_id" in reply else 0)
