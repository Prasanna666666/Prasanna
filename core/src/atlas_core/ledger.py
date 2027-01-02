"""The ledger: every item of every source read in full, kept encrypted beside the indexes, with how far that reading has got.

A source is anything that can hand over, for each item, its id, a version digest and its full text (`Readable`: `fingerprints()` and `get()`, as the
document and mail indexes have them). A source may also give `signals(source_id) -> (labels, has_attachment)`: mail under a label of
`model_skip_labels` and without an attachment is listed and counted but not given to the model. Records the owner keeps in Atlas and calendar
invites are taken apart by code; the rest goes to the local model window by window (understanding.py), newest item first, one window per step, so a
question can always come in between and a restart goes on where it stopped. An item that changed is read again; a source that is revoked or deleted
takes its facts with it."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Collection, Mapping
from dataclasses import astuple, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from kit.db import connect

from .access import AccessCheck
from .evidence import StoredSource
from .rules import load_rules
from .understanding import Fact, amounts, checked_facts, unique, windows

ATTEMPTS = 2  # replies that are not the list asked for, before a window counts as unreadable
MAX_TITLE = 80
SMALL, LARGE = "small", "large"

LOOKS_FOR = 1  # raised when the reader learns a new kind of thing: what was already read is read once more, keeping what it found
_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  source TEXT NOT NULL, id TEXT NOT NULL, version TEXT NOT NULL, dated TEXT, title TEXT NOT NULL DEFAULT '', text_sha TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL, partial INTEGER NOT NULL DEFAULT 0, next INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (source, id));
CREATE INDEX IF NOT EXISTS items_waiting ON items (state, dated DESC);
CREATE TABLE IF NOT EXISTS facts (
  source TEXT NOT NULL, id TEXT NOT NULL, kind TEXT NOT NULL, about TEXT NOT NULL, due TEXT, amount TEXT, currency TEXT, party TEXT NOT NULL,
  reference TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, quote TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS facts_item ON facts (source, id);
"""
# How a record the owner keeps in Atlas (records.render) states a day: no model is needed to read it
_RECORD = re.compile(r"(?:\A|\n)From: ([a-z]+) record\n")
_RECORD_DAYS = {
    "calendar": (("starts", "appointment_travel"),),
    "travel": (("starts", "appointment_travel"),),
    "admin": (("due_on", "deadline"), ("renewal_on", "deadline")),
    "projects": (("due_on", "deadline"),),
    "commitments": (("due_on", "deadline"),),
    "inventory": (("return_by", "deadline"), ("warranty_until", "deadline"), ("maintenance_due", "deadline")),
}
_OVER = r"^(?:status: resolved|journey_status: (?:visited|not_taken)|ownership_status: (?:returned|sold))$"
_EVENT = re.compile(r"BEGIN:VEVENT\r?\n(.*?)END:VEVENT", re.DOTALL)
_SENDER = re.compile(r"\AFrom: *\"?([^\"<\n@]{2,60}?)\"? *(?:<[^\n]*)?\n")


class Readable(Protocol):
    """What a source hands to the reader."""

    def fingerprints(self) -> Mapping[str, tuple[str, str | None]] | None:
        """Source id -> (version digest, ISO time of the item). None while the source may not be read."""
        ...

    def get(self, source_id: str) -> StoredSource | None:
        """The item's full text as it is now, or None."""
        ...


@dataclass(frozen=True)
class Row:
    """One fact with the item it came from."""

    source_type: str
    source_id: str
    title: str
    dated: str | None
    version_sha256: str
    kind: str
    about: str
    due: str | None
    amount: str | None
    currency: str | None
    party: str
    reference: str
    start: int
    end: int
    quote: str


def title_of(stored: StoredSource) -> str:
    """The name the owner knows an item by: a file name, a message's subject, or its first line."""
    if stored.title:
        return stored.title[:MAX_TITLE]
    subject = re.search(r"^Subject: *(.+)$", stored.text[:2000], re.MULTILINE)
    line = subject.group(1) if subject else next((one for one in stored.text.splitlines() if one.strip()), "")
    return " ".join(line.split())[:MAX_TITLE]


def _line(text: str, pattern: str) -> re.Match[str] | None:
    return re.search(pattern, text, re.MULTILINE)


def _record_facts(domain: str, text: str) -> list[Fact]:
    title = _line(text, r"^record: (.+)$")
    if title is None or _line(text, _OVER) is not None:
        return []
    about = " ".join(title.group(1).split())[:90]
    person = _line(text, r"^person: (.+)$")
    reference = _line(text, r"^reference: (\S.{2,39})$")
    facts = []
    for field, kind in _RECORD_DAYS.get(domain, ()):
        found = _line(text, rf"^{field}: (\d{{4}}-\d{{2}}-\d{{2}})[^\n]*$")
        if found is None:
            continue
        party = person.group(1)[:60] if person else ""
        number = reference.group(1) if reference else ""
        facts.append(Fact(kind, about, found.group(1), party=party, reference=number, start=title.start(), end=found.end()))
    return facts


def _invite_facts(text: str) -> list[Fact]:
    facts = []
    for event in _EVENT.finditer(text):
        summary = _line(event.group(1), r"^SUMMARY[^:\n]*:(.+?)\r?$")
        starts = _line(event.group(1), r"^DTSTART[^:\n]*:(\d{4})(\d{2})(\d{2})")
        if starts is None:
            continue
        try:
            day = date(*(int(part) for part in starts.groups())).isoformat()
        except ValueError:
            continue
        about = " ".join(summary.group(1).split())[:90] if summary else ""
        facts.append(Fact("appointment_travel", about, day, start=event.start(), end=min(event.end(), event.start() + 500)))
    return facts


def code_facts(text: str) -> tuple[list[Fact], bool]:
    """What code alone can take from an item: (facts, whether that was all of it, so the model is not needed). A note is the owner's own words,
    so the model reads it."""
    record = _RECORD.search(text[:200])
    if record is not None:
        return _record_facts(record.group(1), text), record.group(1) != "notes"
    return _invite_facts(text), False


class MirrorSource:
    """One source type of the Gmail copy (mail_mirror.py) as the ledger reads it: mail, or the files that came with it."""

    def __init__(self, mirror: Any, source_type: str) -> None:
        self._mirror, self._type = mirror, source_type

    def fingerprints(self) -> Mapping[str, tuple[str, str | None]] | None:
        """See Readable."""
        return self._mirror.fingerprints(self._type)

    def get(self, source_id: str) -> StoredSource | None:
        """The copied item's text, under the grants that hold now."""
        found = self._mirror.get(source_id)
        return found if found is not None and found.source_type == self._type else None

    def signals(self, source_id: str) -> tuple[Collection[str], bool]:
        """(Gmail's labels, whether files came with it)."""
        return self._mirror.flags(source_id) or ((), False)

    def coverage(self) -> Mapping[str, Any]:
        """What the copy could not take in or has not copied yet."""
        return self._mirror.coverage(self._type)


class Ledger:
    """The encrypted store of what every item says, and of how far the reading has got."""

    def __init__(self, path: Path, key: str | None, sources: Mapping[str, Any], *, access: AccessCheck) -> None:
        self._sources, self._access = dict(sources), access
        self._skip = frozenset(load_rules().raw.get("model_skip_labels", ()))
        self._lock = threading.RLock()
        self._set_aside: set[tuple[str, str]] = set()  # items the reader raised on, in this run only
        self._conn = connect(path, key)
        try:
            self._conn.isolation_level = None
            self._conn.execute("PRAGMA secure_delete = ON")
            self._conn.executescript(_SCHEMA)
            if self._conn.execute("PRAGMA user_version").fetchone()[0] < LOOKS_FOR:
                self._conn.execute("UPDATE items SET state='waiting', next=0, attempts=0, failed=0 WHERE state='read'")
                self._conn.execute(f"PRAGMA user_version = {LOOKS_FOR}")
        except BaseException:
            self._conn.close()
            raise

    def close(self) -> None:
        """Close the store."""
        with self._lock:
            self._conn.close()

    @property
    def sources(self) -> tuple[str, ...]:
        """The source types this ledger reads."""
        return tuple(self._sources)

    def add_source(self, source_type: str, source: Readable) -> None:
        """A further source (a live one that keeps its own store): it is read like the others. Its purge must call `purge`."""
        with self._lock:
            self._sources[source_type] = source

    def purge(self, source_type: str) -> None:
        """A revoked or deleted source leaves nothing behind."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute("DELETE FROM facts WHERE source=?", (source_type,))
            self._conn.execute("DELETE FROM items WHERE source=?", (source_type,))
            self._conn.execute("COMMIT")
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _current(self, source: Any) -> Mapping[str, tuple[str, str | None, bool]] | None:
        partly = getattr(source, "reading_items", None)
        if partly is not None:
            return partly()
        found = source.fingerprints()
        return None if found is None else {ident: (version, dated, False) for ident, (version, dated) in found.items()}

    def sync(self, source_type: str) -> bool:
        """Bring the list of items up to what the source holds now. False while the source may not be read."""
        source = self._sources.get(source_type)
        if source is None or not self._access.permitted(source_type):
            return False
        current = self._current(source)
        if current is None:
            return False
        signals = getattr(source, "signals", None)
        with self._lock:
            known = {r["id"]: r["version"] for r in self._conn.execute("SELECT id, version FROM items WHERE source=?", (source_type,))}
            gone = [ident for ident, version in known.items() if ident not in current or current[ident][0] != version]
            new = [ident for ident, entry in current.items() if known.get(ident) != entry[0]]
            if not gone and not new:
                return True
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for ident in gone:
                    self._conn.execute("DELETE FROM facts WHERE source=? AND id=?", (source_type, ident))
                    self._conn.execute("DELETE FROM items WHERE source=? AND id=?", (source_type, ident))
                for ident in new:
                    version, dated, partial = current[ident]
                    labels, attached = signals(ident) if signals is not None else ((), False)
                    state = "skipped" if self._skip.intersection(labels) and not attached else "waiting"
                    self._conn.execute(
                        "INSERT INTO items (source, id, version, dated, state, partial) VALUES (?, ?, ?, ?, ?, ?)",
                        (source_type, ident, version, dated, state, int(partial)),
                    )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return True

    def _next_item(self, allowed: list[str]) -> Any:
        """The newest item still waiting. One the reader failed on steps aside, so that it cannot hold up all the others; it is tried again
        when only such ones are left."""
        marks = ",".join("?" * len(allowed))
        with self._lock:
            waiting = self._conn.execute(
                f"SELECT * FROM items WHERE state IN ('waiting','doubt') AND source IN ({marks}) "  # nosec B608 - only placeholders are built
                "ORDER BY (state='doubt'), dated DESC, source, id LIMIT ?",
                [*allowed, len(self._set_aside) + 1],
            ).fetchall()
        row = next((r for r in waiting if (r["source"], r["id"]) not in self._set_aside), None)
        if row is None and waiting:
            self._set_aside.clear()
            row = waiting[0]
        return row

    def step(self, reader: Callable[[str, str, str], str], *, small: bool) -> bool:
        """Read one window of the newest item still waiting: `reader(source type, window, "small" or "large")` is one model call. Items the small
        model leaves doubtful are read again by the large one once nothing else waits. False when nothing is left. What the reader raises is
        passed on, and nothing is counted: the window is read another time."""
        allowed = [name for name in self._sources if self._access.permitted(name)]
        if not allowed:
            return False
        row = self._next_item(allowed)
        if row is None:
            return False
        stored = self._text_of(row["source"], row["id"])
        if stored is None or not stored.text.strip():
            self._update(row, state="unreadable")
            return True
        made = date.fromisoformat(row["dated"][:10]) if row["dated"] else None
        found, whole = code_facts(stored.text) if row["next"] == 0 else ([], False)
        parts = windows(stored.text)
        low, high = parts[row["next"]]
        failed = int(row["failed"])
        if not whole:
            tier = LARGE if row["state"] == "doubt" or not small else SMALL
            try:
                reply = reader(row["source"], stored.text[low:high], tier)
            except Exception:
                self._set_aside.add((row["source"], row["id"]))
                raise
            facts = checked_facts(reply, stored.text, (low, high), made)
            if tier == SMALL and _doubtful(reply, facts, stored.text[low:high]):
                self._restart(row)
                return True
            if facts is None:
                if int(row["attempts"]) + 1 < ATTEMPTS:
                    self._update(row, attempts=int(row["attempts"]) + 1)
                    return True
                facts, failed = [], failed + 1
            found = [*found, *facts]
        sender = _SENDER.match(stored.text)
        if sender and not _RECORD.search(stored.text[:200]):
            party = " ".join(sender.group(1).split())
            found = [fact if fact.party or fact.kind == "information" else replace(fact, party=party) for fact in found]
        done = whole or row["next"] + 1 >= len(parts)
        state = ("unreadable" if failed else "read") if done else row["state"]
        self._keep(row, found, stored, state=state, position=row["next"] + 1, failed=failed)
        return True

    def _text_of(self, source_type: str, ident: str) -> StoredSource | None:
        source = self._sources[source_type]
        get = getattr(source, "stored_source", None) or source.get
        return get(ident)

    def _update(self, row: Any, **values: Any) -> None:
        names = ", ".join(f"{name}=?" for name in values)
        with self._lock:
            self._conn.execute(
                f"UPDATE items SET {names} WHERE source=? AND id=? AND version=?",  # nosec B608 - fixed column names of this class
                (*values.values(), row["source"], row["id"], row["version"]),
            )

    def _restart(self, row: Any) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM facts WHERE source=? AND id=?", (row["source"], row["id"]))
            self._update(row, state="doubt", next=0, attempts=0, failed=0)

    def _keep(self, row: Any, facts: list[Fact], stored: StoredSource, *, state: str, position: int, failed: int) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                still = self._conn.execute(
                    "SELECT 1 FROM items WHERE source=? AND id=? AND version=? AND next=?", (row["source"], row["id"], row["version"], row["next"])
                ).fetchone()
                if still is not None and self._access.permitted(row["source"]):  # changed, purged or revoked meanwhile: nothing is kept
                    known = [
                        Fact(r["kind"], r["about"], r["due"], r["amount"], r["currency"], r["party"], r["reference"], r["start"], r["end"])
                        for r in self._conn.execute("SELECT * FROM facts WHERE source=? AND id=?", (row["source"], row["id"]))
                    ]
                    for fact in list(unique([*known, *facts]))[len(known) :]:
                        self._conn.execute(
                            "INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (row["source"], row["id"], *astuple(fact), stored.text[fact.start : fact.end]),
                        )
                    self._conn.execute(
                        "UPDATE items SET state=?, next=?, attempts=0, failed=?, title=?, text_sha=? WHERE source=? AND id=?",
                        (state, position, failed, title_of(stored), stored.version_sha256, row["source"], row["id"]),
                    )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def coverage(self, permitted: Collection[str]) -> dict[str, dict[str, int]]:
        """Per source: how many items there are, and how many are read, waiting, unreadable (in whole or part) or left unread on purpose. Items
        the index itself cannot take in (unsupported, damaged, not yet extracted) are counted too, so nothing is missing from the total."""
        out: dict[str, dict[str, int]] = {}
        for source_type in self._sources:
            if source_type not in permitted or not self.sync(source_type):
                continue
            counts = {"read": 0, "waiting": 0, "unreadable": 0, "skipped": 0}
            with self._lock:
                rows = self._conn.execute("SELECT state, partial, count(*) AS n FROM items WHERE source=? GROUP BY state, partial", (source_type,)).fetchall()
            for row in rows:
                state = "waiting" if row["state"] == "doubt" else row["state"]
                if not row["partial"]:  # a partly readable file is counted once, by its index below
                    counts[state] += row["n"]
            report = getattr(self._sources[source_type], "coverage", None)
            if report is not None:
                index = report()
                counts["unreadable"] += int(index.get("failed", 0)) + int(index.get("unsupported", 0))
                counts["waiting"] += int(index.get("pending", 0))
            out[source_type] = counts | {"total": sum(counts.values())}
        return out

    def rows(self, permitted: Collection[str]) -> list[Row]:
        """Every fact of the permitted sources, as their items are now."""
        allowed = [name for name in self._sources if name in permitted and self.sync(name)]
        if not allowed:
            return []
        marks = ",".join("?" * len(allowed))
        with self._lock:
            found = self._conn.execute(
                "SELECT f.*, i.title, i.dated, i.text_sha FROM facts f JOIN items i ON i.source=f.source AND i.id=f.id "  # nosec B608 - only placeholders are built
                f"WHERE f.source IN ({marks}) ORDER BY i.dated DESC, f.source, f.id, f.start",
                allowed,
            ).fetchall()
        return [
            Row(
                r["source"], r["id"], r["title"], r["dated"], r["text_sha"], r["kind"], r["about"], r["due"], r["amount"], r["currency"],
                r["party"], r["reference"], r["start"], r["end"], r["quote"],
            )
            for r in found
        ]  # fmt: skip


def _doubtful(reply: str, facts: list[Fact] | None, window: str) -> bool:
    """Whether the small model's reading of a window should be done again by the large one: no usable list, a day or amount code could not find in
    the window, a bill among several different sums of money, or a sum of money of which nothing was taken."""
    if facts is None:
        return True
    for name, kept in (("amount", sum(1 for f in facts if f.amount)), ("due", sum(1 for f in facts if f.due))):
        if len(re.findall(rf'"{name}"\s*:\s*(?:"[^"]+"|-?\d)', reply)) > kept:
            return True
    priced = {a.value for a in amounts(window) if a.currency}
    if not priced:
        return False
    return not any(f.amount for f in facts) or (len(priced) > 1 and any(f.kind == "bill" for f in facts))
