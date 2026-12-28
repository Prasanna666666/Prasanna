"""The owner's own Calendar, Contacts and Notes records, writable, versioned and undoable (Stage 5; PRD 4.4: editing notes, creating or moving own calendar events and reversible local changes never prompt).

An encrypted store of its own (its own file and key). Every change is an append-only history row holding the full before and after, so:

* **Undo is exact.** `undo` restores the `before` of the change, but only while the record is still at the version that change produced (otherwise another change happened since: a conflict, never a guess).
* **Edits are checked.** A change names the version it was made against; a stale version is a conflict, so two writers cannot silently overwrite each other.
* **Deleting is soft.** A deleted record stays in the history and can be restored. Removing a record for good is a different, irreversible operation that this store does not offer: it is an approval-gated
  action elsewhere (PRD 4.4 category 3).
* **Originals are untouched.** Records imported from a source are never modified; this store is an overlay of the owner's own edits, with each row's origin recorded.

Nothing here sends anything anywhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kit.db import connect

from .errors import CoreError
from .finance_calc import DUPLICATE_OF, MONEY_DOMAIN, CalcError, all_transactions, month_figures, planned_bills, transactions
from .health_calc import HEALTH_DOMAIN
from .mail import Listed, ListPage
from .records import DOCUMENT_REF, Record, RecordError, as_message, check_times

SCHEMA_VERSION = 4  # encrypted action-intent anchor; older builds must not bypass it on rollback
MAX_PROJECT_DEPENDENCY_DEPTH = 500
_UNDONE, _UNDO_PENDING = 1, 2  # receipts.undone: 0 eligible, 1 undone, 2 a remote compensation was sent and its outcome is unknown
MAX_WELLNESS_REVISION = 2_147_483_647
MAX_BRIEFING_MAIL_MARKS = 40

# Private paperwork is ordered over the whole selected domain, before a page
# boundary. Only an exact, real civil day on an open record is a deadline.
_PAPERWORK_READ_DAY = "json_extract(fields, '$.due_on')"
_PAPERWORK_OPEN = "json_extract(fields, '$.status')='open'"
_PAPERWORK_DEADLINE = f"({_PAPERWORK_OPEN} AND {_PAPERWORK_READ_DAY}=date({_PAPERWORK_READ_DAY}, '+0 days'))"
_PAPERWORK_PAGE = (  # the interpolated parts are module constants above; every value is a bound parameter
    "SELECT * FROM records WHERE domain=? AND deleted=0 ORDER BY "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    f"CASE WHEN {_PAPERWORK_DEADLINE} THEN 0 WHEN {_PAPERWORK_OPEN} THEN 1 ELSE 2 END, "
    f"CASE WHEN {_PAPERWORK_DEADLINE} THEN {_PAPERWORK_READ_DAY} END, "
    "date DESC, record_id DESC LIMIT ? OFFSET ?"
)
_DEFAULT_PAGE = "SELECT * FROM records WHERE domain=? AND deleted=0 ORDER BY date DESC, record_id DESC LIMIT ? OFFSET ?"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (record_id TEXT PRIMARY KEY, domain TEXT NOT NULL, version INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0, date TEXT NOT NULL, title TEXT NOT NULL, fields TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS records_visible_page ON records(domain, date DESC, record_id DESC) WHERE deleted=0;
CREATE TABLE IF NOT EXISTS history (seq INTEGER PRIMARY KEY AUTOINCREMENT, record_id TEXT NOT NULL, version INTEGER NOT NULL, op TEXT NOT NULL, before TEXT, after TEXT, at TEXT NOT NULL, origin TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS history_record ON history(record_id);
CREATE TABLE IF NOT EXISTS audit_anchor (one INTEGER PRIMARY KEY CHECK (one = 1), seq INTEGER NOT NULL, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_intent_anchor (one INTEGER PRIMARY KEY CHECK (one = 1), byte_count INTEGER NOT NULL CHECK (byte_count >= 0), digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_approval_anchor (one INTEGER PRIMARY KEY CHECK (one = 1), byte_count INTEGER NOT NULL CHECK (byte_count >= 0), digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts (action_id TEXT PRIMARY KEY, name TEXT NOT NULL, payload TEXT NOT NULL, result TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS approval_receipts (name TEXT NOT NULL, intent_key TEXT NOT NULL, payload_digest TEXT NOT NULL, approval_id TEXT NOT NULL, category INTEGER NOT NULL, PRIMARY KEY(name, intent_key));
CREATE TABLE IF NOT EXISTS bulk_runs (bulk_id TEXT PRIMARY KEY, items TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS baseline (owner TEXT PRIMARY KEY, seq INTEGER NOT NULL, at TEXT NOT NULL, sources TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wellness_plan (singleton INTEGER PRIMARY KEY CHECK (singleton=1), revision INTEGER NOT NULL, meals TEXT NOT NULL, fitness TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS medication_log (id TEXT PRIMARY KEY, recorded_at TEXT NOT NULL, name TEXT NOT NULL, note TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS medication_log_recent ON medication_log (recorded_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS medication_log_removed (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS bill_payment_links (plan_id TEXT PRIMARY KEY, expense_id TEXT, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS finance_review_notes (item_id TEXT PRIMARY KEY, decision TEXT, record_id TEXT, evidence TEXT NOT NULL, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS saved_portfolio (slot INTEGER PRIMARY KEY CHECK(slot=1), revision INTEGER NOT NULL, document BLOB);
CREATE TABLE IF NOT EXISTS briefing_priority_mail (source_id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, version TEXT NOT NULL, expires_utc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approval_queue (approval_id TEXT PRIMARY KEY, expires_utc TEXT NOT NULL, action TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS approval_queue_expiry ON approval_queue (expires_utc);
CREATE TABLE IF NOT EXISTS heating_program (slot INTEGER PRIMARY KEY CHECK(slot=1), program TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS household_workspace (name TEXT PRIMARY KEY, revision INTEGER NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS record_origins (record_id TEXT PRIMARY KEY, origin TEXT NOT NULL);  -- UC-018: where an imported record came from (JSON), kept beside the record
CREATE TABLE IF NOT EXISTS erased_records (record_id TEXT PRIMARY KEY, domain TEXT NOT NULL, erased_at TEXT NOT NULL);  -- GDPR Art. 17: the receipt of an erasure (id and time only, never content)


"""

RESTRICTED_ERASE_DOMAINS = frozenset({MONEY_DOMAIN, HEALTH_DOMAIN})  # the owner-only erasure actions for Finance and Health (approval-gated)
DUPLICATE_ORIGIN = "owner_finance_duplicate"  # the history origin of a duplicate mark: it never makes an owner entry unremovable

MAX_OTHER_FILES = 20  # other imported files remembered for one reading


class StoreError(Exception):
    """A change was refused. Carries a code (not_found, exists, conflict, nothing_to_undo, wrong_domain) and never record content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Stored:
    """A stored record with its version and whether it has been deleted."""

    record: Record
    version: int
    deleted: bool


@dataclass(frozen=True)
class FinanceChange:
    """One owner decision from the Finance review (UC-017): `duplicate` marks or clears a repeat, `bill` links or clears a bill's payment, and `note`
    saves or (decision None) clears a decision about one exception. `record_id` is the other record, when there is one."""

    kind: str
    target: str
    record_id: str | None
    decision: str | None = None
    evidence: str = ""


FinanceLedger = tuple[list[Record], dict[str, tuple[str | None, int]], dict[str, tuple[str, str | None, str, int]]]


def _now() -> datetime:
    return datetime.now(UTC)


def _dump(record: Record | None, deleted: bool = False) -> str | None:
    if record is None:
        return None
    return json.dumps(
        {"id": record.record_id, "domain": record.domain, "date": record.date, "title": record.title, "fields": dict(record.fields), "deleted": deleted},
        sort_keys=True,
    )


def _load(text: str) -> tuple[Record, bool]:
    d = json.loads(text)
    return Record(d["id"], d["domain"], d["date"], d["title"], d["fields"]), bool(d["deleted"])


def _stored(row: Any) -> Stored:
    record = Record(row["record_id"], row["domain"], row["date"], row["title"], json.loads(row["fields"]))
    return Stored(record, int(row["version"]), bool(row["deleted"]))


class RecordStore:
    """SQLite store of owner records by domain, with versions, history, approvals, receipts, anchors and undo state."""

    def __init__(self, path: Path, key: str | None, domains: frozenset[str], clock: Callable[[], datetime] = _now) -> None:
        self._domains, self._clock, self._lock = domains, clock, threading.RLock()
        self._path, self._key = path, key
        self._page_session = secrets.token_hex(16)  # restored or reopened stores must refuse old pagination cursors
        self._conn = connect(path, key)
        try:  # ATLAS-CORE-084: a constructor that fails after acquiring its connection closes it here, at the acquisition site
            self._conn.isolation_level = None
            self._conn.execute("PRAGMA temp_store=MEMORY")  # never spill private record sorts into an external temp database
            with self._lock:
                if self._conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:  # refuse BEFORE any DDL: an older app must not alter a newer store
                    raise StoreError("newer_store")
                self._conn.executescript(_SCHEMA)
                self._conn.execute("CREATE TABLE IF NOT EXISTS owner_write_policy (key TEXT PRIMARY KEY, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)))")
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except BaseException:
            self._conn.close()
            raise

    # -- action receipts (ATLAS-ACT-019): what an executed action needs for its undo, kept in this encrypted store so undo survives a restart ----
    def bind_action_approval(self, name: str, key: str, digest: str, approval_id: str, category: int) -> None:
        """Persist only the consumed approval link, before marking the action ready to send."""
        with self._lock:
            previous = int(self._conn.execute("PRAGMA synchronous").fetchone()[0])
            self._conn.execute("PRAGMA synchronous=FULL")
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO approval_receipts (name, intent_key, payload_digest, approval_id, category) VALUES (?,?,?,?,?)",
                    (name, key, digest, approval_id, category),
                )
            finally:
                self._conn.execute(f"PRAGMA synchronous={previous}")

    def action_approval(self, name: str, key: str, digest: str) -> tuple[str, int] | None:
        """Return the approval stored for this action, key and digest as a pair, or None when none is stored."""
        with self._lock:
            row = self._conn.execute(
                "SELECT approval_id, category FROM approval_receipts WHERE name=? AND intent_key=? AND payload_digest=?", (name, key, digest)
            ).fetchone()
        return None if row is None else (str(row["approval_id"]), int(row["category"]))

    def briefing_mail_marks(self, grant: str, now: str) -> list[tuple[str, str]]:
        """Return the briefing mail marks of a grant still in force at the time, as source and time pairs."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id, version FROM briefing_priority_mail WHERE grant_id=? AND expires_utc>? ORDER BY source_id",
                (grant, now),
            ).fetchall()
            return [(str(row[0]), str(row[1])) for row in rows]

    def change_briefing_mail_mark(
        self,
        source_id: str,
        grant: str,
        version: str,
        expires: str,
        now: str,
        *,
        before_commit: Callable[[], None] = lambda: None,
    ) -> bool:
        """Set or clear a briefing mail mark in one immediate transaction, rolling back if the change fails."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("DELETE FROM briefing_priority_mail WHERE expires_utc<=? OR grant_id<>?", (now, grant))
                count = self._conn.execute("SELECT COUNT(*) FROM briefing_priority_mail WHERE source_id<>?", (source_id,)).fetchone()[0]
                if count >= MAX_BRIEFING_MAIL_MARKS:
                    self._conn.execute("ROLLBACK")
                    return False
                self._conn.execute("INSERT OR REPLACE INTO briefing_priority_mail VALUES (?,?,?,?)", (source_id, grant, version, expires))
                before_commit()
                self._conn.execute("COMMIT")
                return True
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def unmark_briefing_mail(self, source_id: str, *, before_commit: Callable[[], None] = lambda: None) -> None:
        """Remove the briefing mail mark for a source, calling the hook just before the change is committed."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("DELETE FROM briefing_priority_mail WHERE source_id=?", (source_id,))
                before_commit()
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def save_approval_draft(self, approval_id: str, expires_utc: str, action: str, body: dict[str, Any], now: str, limit: int) -> bool:
        """Save or replace the draft body of an approval, with its expiry and action."""
        with self._lock:
            self._conn.execute("DELETE FROM approval_queue WHERE expires_utc <= ?", (now,))
            total = self._conn.execute("SELECT COUNT(*) FROM approval_queue").fetchone()[0]
            if total >= limit:
                return False
            self._conn.execute("INSERT INTO approval_queue VALUES (?,?,?,?)", (approval_id, expires_utc, action, json.dumps(body, sort_keys=True)))
            return True

    def approval_drafts(self, now: str) -> list[tuple[str, str, str]]:
        """Return the approval drafts that have not expired by the given time, as id, expiry and action."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT approval_id, expires_utc, action FROM approval_queue WHERE expires_utc > ? ORDER BY expires_utc, approval_id", (now,)
            ).fetchall()
            return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]

    def approval_draft(self, approval_id: str) -> dict[str, Any] | None:
        """Return the saved action and body of an approval draft, or None when there is none."""
        with self._lock:
            row = self._conn.execute("SELECT action, body FROM approval_queue WHERE approval_id = ?", (approval_id,)).fetchone()
            return dict(json.loads(row[1]), action=row[0]) if row is not None else None

    def prune_approval_drafts(self, now: str, approval_id: str | None = None) -> None:
        """Delete expired approval drafts, or the single draft for the given approval identifier."""
        with self._lock:
            self._conn.execute("DELETE FROM approval_queue WHERE expires_utc <= ? OR approval_id = ?", (now, approval_id))

    def put_receipt(self, action_id: str, name: str, payload: dict[str, Any], result: dict[str, Any]) -> None:
        """Store the receipt of an executed action with its name, payload and result."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO receipts (action_id, name, payload, result) VALUES (?,?,?,?)",
                (action_id, name, json.dumps(payload, sort_keys=True), json.dumps(result, sort_keys=True)),
            )

    def receipt(self, action_id: str) -> tuple[str, dict[str, Any], dict[str, Any], bool] | None:
        """Return the stored receipt for an action as name, payload, result and undo flag, or None."""
        with self._lock:
            row = self._conn.execute("SELECT name, payload, result, undone FROM receipts WHERE action_id=?", (action_id,)).fetchone()
        return None if row is None else (str(row["name"]), json.loads(row["payload"]), json.loads(row["result"]), row["undone"] == _UNDONE)

    # -- the audit anchor (ATLAS-ACT-019): the last audit entry's sequence and digest, kept OUTSIDE the audit file, so a deleted or truncated
    # audit is told apart from a first run ----------------------------------------------------------------------------------------------------
    def set_audit_anchor(self, seq: int, digest: str) -> None:
        """Store the audit chain anchor as a sequence number and a digest."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_anchor (one, seq, digest) VALUES (1,?,?) ON CONFLICT(one) DO UPDATE SET seq=excluded.seq, digest=excluded.digest",
                (seq, digest),
            )

    def audit_anchor(self) -> tuple[int, str] | None:
        """Return the stored audit chain anchor as a sequence number and digest, or None."""
        with self._lock:
            row = self._conn.execute("SELECT seq, digest FROM audit_anchor WHERE one=1").fetchone()
        return None if row is None else (int(row["seq"]), str(row["digest"]))

    def action_intent_anchor(self) -> tuple[int, str] | None:
        """Return the stored action-intent anchor as a byte count and digest, or None."""
        with self._lock:
            row = self._conn.execute("SELECT byte_count, digest FROM action_intent_anchor WHERE one=1").fetchone()
        return None if row is None else (int(row["byte_count"]), str(row["digest"]))

    def set_action_intent_anchor(self, size: int, digest: str) -> None:
        """Store the action-intent anchor as a byte count and digest, replacing the single stored row."""
        with self._lock:
            count = self._conn.execute(
                "INSERT INTO action_intent_anchor (one, byte_count, digest) VALUES (1,?,?) "
                "ON CONFLICT(one) DO UPDATE SET byte_count=excluded.byte_count, digest=excluded.digest "
                "WHERE action_intent_anchor.byte_count < excluded.byte_count "
                "OR (action_intent_anchor.byte_count = excluded.byte_count AND action_intent_anchor.digest = excluded.digest)",
                (size, digest),
            ).rowcount
            if count != 1:
                raise StoreError("action_intent_state_corrupt")

    def action_approval_anchor(self) -> tuple[int, str] | None:
        """Return the stored action-approval anchor as a byte count and digest, or None."""
        with self._lock:
            row = self._conn.execute("SELECT byte_count, digest FROM action_approval_anchor WHERE one=1").fetchone()
        return None if row is None else (int(row["byte_count"]), str(row["digest"]))

    def set_action_approval_anchor(self, size: int, digest: str) -> None:
        """Store the action-approval anchor as a byte count and digest, replacing the single stored row."""
        with self._lock:
            count = self._conn.execute(
                "INSERT INTO action_approval_anchor (one, byte_count, digest) VALUES (1,?,?) "
                "ON CONFLICT(one) DO UPDATE SET byte_count=excluded.byte_count, digest=excluded.digest "
                "WHERE action_approval_anchor.byte_count < excluded.byte_count "
                "OR (action_approval_anchor.byte_count = excluded.byte_count AND action_approval_anchor.digest = excluded.digest)",
                (size, digest),
            ).rowcount
            if count != 1:
                raise StoreError("action_intent_state_corrupt")

    def has_action_receipts(self) -> bool:
        """Return whether any action receipt has been stored."""
        with self._lock:
            return self._conn.execute("SELECT 1 FROM receipts LIMIT 1").fetchone() is not None

    def mark_undone(self, action_id: str) -> None:
        """Mark a receipt as undone."""
        with self._lock:
            self._conn.execute("UPDATE receipts SET undone=1 WHERE action_id=?", (action_id,))

    # The undo intent of an action whose undo is a remote compensation (UC-L14): recorded BEFORE the compensation is sent, cleared only when the
    # compensation provably did nothing, replaced by the undone mark when it is confirmed. A receipt still holding the intent after an interruption
    # has an unknown outcome and is never compensated a second time. Stored in the same column (2); a build that predates it reads it as undone.
    def begin_undo(self, action_id: str) -> bool:
        """Mark a receipt's undo as pending and return whether the change was made."""
        with self._lock:
            return self._conn.execute(f"UPDATE receipts SET undone={_UNDO_PENDING} WHERE action_id=? AND undone=0", (action_id,)).rowcount == 1  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters

    def clear_undo(self, action_id: str) -> None:
        """Clear a pending undo on a receipt so that it is no longer marked as in progress."""
        with self._lock:
            self._conn.execute(f"UPDATE receipts SET undone=0 WHERE action_id=? AND undone={_UNDO_PENDING}", (action_id,))  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters

    def undo_pending(self, action_id: str) -> bool:
        """Return whether a receipt's undo is still pending."""
        with self._lock:
            row = self._conn.execute("SELECT undone FROM receipts WHERE action_id=?", (action_id,)).fetchone()
        return row is not None and row["undone"] == _UNDO_PENDING

    # -- bulk runs (UC-035): which action each item of one bulk change became, so the whole run can be undone, item by item, after a restart --------
    def put_bulk(self, bulk_id: str, items: list[list[str]]) -> None:
        """Store a bulk run with its items."""
        with self._lock:
            self._conn.execute("INSERT INTO bulk_runs (bulk_id, items) VALUES (?,?)", (bulk_id, json.dumps(items)))

    def bulk(self, bulk_id: str) -> tuple[list[list[str]], bool] | None:
        """Return a bulk run's items and whether it has been undone, or None when the run is unknown."""
        with self._lock:
            row = self._conn.execute("SELECT items, undone FROM bulk_runs WHERE bulk_id=?", (bulk_id,)).fetchone()
        return None if row is None else (json.loads(row["items"]), bool(row["undone"]))

    def mark_bulk_undone(self, bulk_id: str) -> None:
        """Mark a bulk run as undone."""
        with self._lock:
            self._conn.execute("UPDATE bulk_runs SET undone=1 WHERE bulk_id=?", (bulk_id,))

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()

    # -- the "last looked" baseline (UC-005): the history position and the indexed sources' content hashes the owner last saw, durable here ------
    def baseline(self, owner: str) -> tuple[int, str, dict[str, list[str]]] | None:
        """Return the owner's baseline as a sequence number, time and sources, or None when none is set."""
        with self._lock:
            row = self._conn.execute("SELECT seq, at, sources FROM baseline WHERE owner=?", (owner,)).fetchone()
        return None if row is None else (int(row["seq"]), str(row["at"]), json.loads(row["sources"]))

    def set_baseline(
        self,
        owner: str,
        seq: int,
        sources: dict[str, list[str]],
        *,
        before_commit: Callable[[], None] = lambda: None,
    ) -> str:
        """Set the owner's baseline sequence and sources, with the current time, in one immediate transaction."""
        at = self._clock().isoformat()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if self.latest_seq() != seq:
                    raise StoreError("conflict")
                self._conn.execute(
                    "INSERT INTO baseline (owner, seq, at, sources) VALUES (?,?,?,?) "
                    "ON CONFLICT(owner) DO UPDATE SET seq=excluded.seq, at=excluded.at, sources=excluded.sources",
                    (owner, seq, at, json.dumps(sources, sort_keys=True)),
                )
                before_commit()
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        return at

    def written(self) -> int:
        """How many rows this store has changed since it was opened: a cheap sign that something was saved."""
        with self._lock:
            return self._conn.total_changes

    def latest_seq(self) -> int:
        """Return the highest sequence number in the history, or 0 when the history is empty."""
        with self._lock:
            return int(self._conn.execute("SELECT coalesce(max(seq), 0) FROM history").fetchone()[0])

    def changes_since(self, seq: int) -> list[dict[str, Any]]:
        """Per record changed after history position `seq`: whether it existed then, whether it exists now, whether it differs, its domain, current
        title and the time of its latest change. A record created and removed again in between existed at neither point and is left out by the caller."""
        out = []
        with self._lock:
            # One statement: the changed records, their current row and the state just before `seq` (the latest history row at or below it).
            rows = self._conn.execute(
                "SELECT c.record_id, c.at, "
                "(SELECT h.after FROM history h WHERE h.record_id=c.record_id AND h.seq <= ? ORDER BY h.seq DESC LIMIT 1) AS before_after, "
                "r.domain, r.deleted, r.date, r.title, r.fields "
                "FROM (SELECT record_id, max(at) AS at FROM history WHERE seq > ? GROUP BY record_id) AS c "
                "JOIN records r ON r.record_id=c.record_id ORDER BY c.record_id",  # every history row is written with its record row; none without one
                (seq, seq),
            ).fetchall()
            for row in rows:
                before = row["before_after"]
                was = None if before is None else json.loads(before)
                existed = was is not None and not was["deleted"]
                exists = not row["deleted"]
                same = (
                    was is not None
                    and existed
                    and exists
                    and (was["date"], was["title"], was["fields"]) == (row["date"], row["title"], json.loads(row["fields"]))
                )
                out.append(
                    {
                        "id": row["record_id"],
                        "domain": row["domain"],
                        "existed": existed,
                        "exists": exists,
                        "same": same,
                        "title": row["title"],
                        "at": row["at"],
                    }
                )
        return out

    # -- reading --------------------------------------------------------------------------------------------------------------------------------
    def get(self, record_id: str, *, include_deleted: bool = False, domain: str | None = None) -> Stored:
        """Return a stored record and its state, optionally including deleted ones; raise when it is missing."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM records WHERE record_id=?", (record_id,)).fetchone()
        if row is None or (row["deleted"] and not include_deleted) or (domain is not None and row["domain"] != domain):
            raise StoreError("not_found")
        return _stored(row)

    def in_domain(self, domain: str) -> list[Stored]:
        """Return the live records in a domain, in the order the query gives."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM records WHERE domain=? AND deleted=0 ORDER BY date, record_id", (domain,)).fetchall()
        return [_stored(row) for row in rows]

    def page(self, domain: str, *, offset: int, limit: int, expected_revision: str | None = None) -> tuple[int, str, list[Stored]]:
        """Read one sorted page and metadata from the same store snapshot. Never merge pages across edits."""
        with self._lock:
            # A second database connection can commit while the local thread lock is held.
            # A read transaction pins total, cursor generation and the selected rows together.
            self._conn.execute("BEGIN")
            try:
                total = int(self._conn.execute("SELECT count(*) FROM records WHERE domain=? AND deleted=0", (domain,)).fetchone()[0])
                last = self._conn.execute("SELECT seq FROM sqlite_sequence WHERE name='history'").fetchone()
                sequence = int(last[0]) if last is not None else 0
                revision = hashlib.sha256(f"{self._page_session}:{domain}:{total}:{sequence}".encode()).hexdigest()[:20]
                if expected_revision is not None and expected_revision != revision:
                    raise StoreError("conflict")
                if offset > total or (offset != 0 and offset == total):
                    raise StoreError("not_found")
                page_query = _PAPERWORK_PAGE if domain == "admin" else _DEFAULT_PAGE
                rows = self._conn.execute(page_query, (domain, limit, offset)).fetchall()
            finally:
                self._conn.execute("ROLLBACK")  # read-only snapshot, including early exits
        return total, revision, [_stored(row) for row in rows]

    def history(self, record_id: str) -> list[dict[str, Any]]:
        """Return the change history of one record, one entry per change."""
        with self._lock:
            rows = self._conn.execute("SELECT seq, version, op, at, origin, undone FROM history WHERE record_id=? ORDER BY seq", (record_id,)).fetchall()
        return [dict(r) for r in rows]

    # -- writing: one transaction = the row and its history entry --------------------------------------------------------------------------------
    def _check(self, record: Record) -> None:
        if record.domain not in self._domains:
            raise StoreError("wrong_domain")
        try:
            check_times(record)
        except RecordError as error:
            raise StoreError(error.code) from None

    def _check_project_dependencies(self, record: Record) -> None:
        """Validate owner-only project links under the same lock as write and version checks."""
        if record.domain != "projects":
            return
        seen = {record.record_id}
        next_id = record.fields.get("blocked_by", "")
        while next_id:
            if next_id in seen:
                raise StoreError("dependency_cycle")
            seen.add(next_id)
            if len(seen) > MAX_PROJECT_DEPENDENCY_DEPTH:
                raise StoreError("dependency_cycle")  # keep one malformed or extremely deep chain from blocking the store
            try:
                dependency = self.get(next_id, domain="projects")
            except StoreError:
                raise StoreError("dependency_missing") from None
            if record.fields.get("status") == "resolved" and dependency.record.fields.get("status") != "resolved":
                raise StoreError("dependency_open")
            next_id = dependency.record.fields.get("blocked_by", "")

    def _write(self, op: str, before: str | None, after: Record, deleted: bool, version: int, origin: str, also: Callable[[int], None] | None = None) -> int:
        """`also(new_seq)` runs inside the same transaction, after the history row exists: all of it commits, or none of it."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            seq = self._write_rows(op, before, after, deleted, version, origin)
            if also is not None:
                also(seq)
            self._conn.execute("COMMIT")
            return seq
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    def _write_rows(self, op: str, before: str | None, after: Record, deleted: bool, version: int, origin: str) -> int:
        self._conn.execute(
            "INSERT INTO records (record_id, domain, version, deleted, date, title, fields) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET version=excluded.version, deleted=excluded.deleted, date=excluded.date, title=excluded.title, fields=excluded.fields",
            (after.record_id, after.domain, version, int(deleted), after.date, after.title, json.dumps(dict(after.fields), sort_keys=True)),
        )
        cursor = self._conn.execute(
            "INSERT INTO history (record_id, version, op, before, after, at, origin) VALUES (?,?,?,?,?,?,?)",
            (after.record_id, version, op, before, _dump(after, deleted), self._clock().isoformat(), origin),
        )
        return int(cursor.lastrowid or 0)

    def _wellness_plan(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT revision, meals, fitness FROM wellness_plan WHERE singleton=1").fetchone()
        return dict(row) if row is not None else {"revision": 0, "meals": "", "fitness": ""}

    def wellness_plan(self, draft: dict[str, Any] | None, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> dict[str, Any]:
        """Return the wellness plan, or save a draft to it when the change is permitted."""
        with self._lock:
            if draft is None:
                return self._wellness_plan()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                current = self._wellness_plan()
                if current["revision"] != draft["revision"] or current["revision"] >= MAX_WELLNESS_REVISION:
                    raise StoreError("conflict")
                result = {"revision": current["revision"] + 1, "meals": draft["meals"].strip(), "fitness": draft["fitness"].strip()}
                self._conn.execute(
                    "INSERT INTO wellness_plan (singleton, revision, meals, fitness) VALUES (1, ?, ?, ?) "
                    "ON CONFLICT(singleton) DO UPDATE SET revision=excluded.revision, meals=excluded.meals, fitness=excluded.fitness",
                    (result["revision"], result["meals"], result["fitness"]),
                )

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return result
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def medication_log(self, before: str | None = None) -> dict[str, Any]:
        """Return one page of the medication log, with the entries before the optional cursor."""
        header = "SELECT id, recorded_at, name, note FROM medication_log "
        order = "ORDER BY recorded_at DESC, id DESC LIMIT 51"
        with self._lock:
            if before is None:
                rows = self._conn.execute(header + order).fetchall()
            else:
                edge = self._conn.execute("SELECT recorded_at, id FROM medication_log WHERE id=?", (before,)).fetchone()
                if edge is None:
                    raise StoreError("not_found")
                rows = self._conn.execute(header + "WHERE (recorded_at, id)<(?,?) " + order, (edge["recorded_at"], edge["id"])).fetchall()
            return {"entries": [dict(row) for row in rows[:50]], "has_earlier": len(rows) > 50}  # noqa: PLR2004 - fixed response size

    def medication_entries(self, ids: list[str]) -> list[dict[str, Any]]:
        """The stored entries with exactly these ids; an id that is not stored is simply absent."""
        query = "SELECT id, recorded_at, name, note FROM medication_log WHERE id=?"
        with self._lock:
            rows = [self._conn.execute(query, (entry_id,)).fetchone() for entry_id in dict.fromkeys(ids)]
            return [dict(row) for row in rows if row is not None]

    def change_medication_log(self, payload: dict[str, Any], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> str:
        """Apply a change to the medication log if it is permitted, in one transaction."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                status = self._medication_change(payload)

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return status
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _medication_change(self, payload: dict[str, Any]) -> str:
        item = payload["id"]
        if "name" not in payload:
            removed = self._conn.execute("DELETE FROM medication_log WHERE id=?", (item,)).rowcount
            if removed:
                self._conn.execute("INSERT OR IGNORE INTO medication_log_removed (id) VALUES (?)", (item,))
            return "removed" if removed else "already_removed"
        if self._conn.execute("SELECT 1 FROM medication_log_removed WHERE id=?", (item,)).fetchone():
            raise StoreError("conflict")
        seen = self._conn.execute("SELECT id, recorded_at, name, note FROM medication_log WHERE id=?", (item,)).fetchone()
        if seen is not None:
            if dict(seen) != payload:
                raise StoreError("conflict")
            return "already_saved"
        self._conn.execute(
            "INSERT INTO medication_log (id, recorded_at, name, note) VALUES (?,?,?,?)", (item, payload["recorded_at"], payload["name"], payload["note"])
        )
        return "saved"

    def reversible_writes(self) -> bool:
        """The owner's private action preference travels with the encrypted edits store and its backup."""
        with self._lock:
            row = self._conn.execute("SELECT allowed FROM owner_write_policy WHERE key='reversible'").fetchone()
            return row is None or (type(row[0]) is int and row[0] == 1)

    def set_reversible_writes(self, allowed: bool) -> None:
        """Store whether reversible writes are allowed, refusing any value that is not a boolean."""
        if type(allowed) is not bool:
            raise StoreError("invalid_preference")
        with self._lock:
            self.reversible_writes()
            self._conn.execute(
                "INSERT INTO owner_write_policy (key,allowed) VALUES ('reversible',?) ON CONFLICT(key) DO UPDATE SET allowed=excluded.allowed",
                (int(allowed),),
            )

    def import_owner_rows(
        self,
        records: list[Record],
        commit_if_permitted: Callable[[Callable[[], None]], bool],
        *,
        domain: str,
        origin: str,
        origins: dict[str, str] | None = None,
    ) -> int:
        """One transaction for validated owner-selected rows. Only exact, undeleted duplicates are skipped. `origins` maps a new record's id to its
        source locator (JSON text); a duplicate keeps the locator it was first imported with."""
        for record in records:
            self._check(record)
            if record.domain != domain or domain not in (HEALTH_DOMAIN, MONEY_DOMAIN):
                raise StoreError("wrong_domain")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                added = 0
                for record in records:
                    if self._import_owner_row(record, origin):
                        added += 1
                        if origins is not None and record.record_id in origins:  # a new record keeps the locator it was imported with
                            self._conn.execute("INSERT INTO record_origins (record_id, origin) VALUES (?,?)", (record.record_id, origins[record.record_id]))
                    elif origins is not None and record.record_id in origins:
                        self._note_other_file(record.record_id, origins[record.record_id])

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return added
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _note_other_file(self, record_id: str, locator: str) -> None:
        """UC-018: the same reading imported again from a file with other content. The first locator stays; the other file's digest is kept."""
        row = self._conn.execute("SELECT origin FROM record_origins WHERE record_id=?", (record_id,)).fetchone()
        if row is None:
            return  # imported before locators were kept: nothing is guessed about where it first came from
        kept, seen = json.loads(row["origin"]), json.loads(locator).get("sha256")
        others = kept.get("other_files", [])
        if seen and seen != kept.get("sha256") and seen not in others and len(others) < MAX_OTHER_FILES:
            kept["other_files"] = [*others, seen]
            self._conn.execute("UPDATE record_origins SET origin=? WHERE record_id=?", (json.dumps(kept, sort_keys=True), record_id))

    def _import_owner_row(self, record: Record, origin: str) -> bool:
        row = self._conn.execute("SELECT * FROM records WHERE record_id=?", (record.record_id,)).fetchone()
        if row is not None:
            current = _stored(row)
            if (
                _without_owner_links(current.record) != record
            ):  # the owner's duplicate mark (UC-L23) and attached document (UC-057) are not a different source row
                raise StoreError("conflict")
            if not current.deleted:
                return False
            if origin != "legacy_finance_migration" or not self._restore_legacy_rollback(current):
                raise StoreError("conflict")
            return True
        self._write_rows("create", None, record, False, 1, origin)
        return True

    def record_origin(self, record_id: str, domain: str) -> tuple[bool, str | None, str | None]:
        """Whether a live record of `domain` exists, its source locator if one was recorded at import (None for older records), and the source label
        the record carries (for an owner entry, which has no file)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT r.domain, r.deleted, r.fields, o.origin FROM records r LEFT JOIN record_origins o ON o.record_id=r.record_id WHERE r.record_id=?",
                (record_id,),
            ).fetchone()
        if row is None or row["deleted"] or row["domain"] != domain:
            return False, None, None
        return True, row["origin"], json.loads(row["fields"]).get("source")

    def _restore_legacy_rollback(self, stored: Stored) -> bool:
        """Only undo a prior migration's own tombstone, and only for the identical record."""
        last = self._conn.execute(
            "SELECT seq, op, origin, undone FROM history WHERE record_id=? ORDER BY seq DESC LIMIT 1", (stored.record.record_id,)
        ).fetchone()
        if last is None or (last["op"], last["origin"], last["undone"]) != ("delete", "migration_rollback", 0):
            return False
        self._write_rows("restore", _dump(stored.record, True), stored.record, False, stored.version + 1, "legacy_finance_migration")
        self._conn.execute("UPDATE history SET undone=1 WHERE seq=?", (last["seq"],))
        return True

    def _bill_links(self) -> dict[str, tuple[str | None, int]]:
        return {r["plan_id"]: (r["expense_id"], r["revision"]) for r in self._conn.execute("SELECT * FROM bill_payment_links")}

    def read_heating_program(self) -> dict[str, Any] | None:
        """Return the saved heating program, or None when none is stored."""
        with self._lock:
            row = self._conn.execute("SELECT program FROM heating_program WHERE slot=1").fetchone()
            return json.loads(row["program"]) if row else None

    def write_heating_program(self, program: dict[str, Any] | None) -> None:
        """Save the heating program, or delete it when None is given."""
        with self._lock:
            if program is None:
                self._conn.execute("DELETE FROM heating_program WHERE slot=1")
            else:
                self._conn.execute("INSERT OR REPLACE INTO heating_program (slot, program) VALUES (1,?)", (json.dumps(program),))

    def household(self, name: str) -> tuple[int, dict[str, Any] | None]:
        """UC-065 / UC-066: one owner workspace document and the revision a change must name."""
        with self._lock:
            row = self._conn.execute("SELECT revision, state FROM household_workspace WHERE name=?", (name,)).fetchone()
            return (row["revision"], json.loads(row["state"])) if row else (0, None)

    def save_household(self, name: str, expected: int, state: dict[str, Any], owner_active: Callable[[], bool]) -> int | None:
        """Replace the document in one transaction. None when it changed since it was read; the owner is checked again before the commit."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT revision FROM household_workspace WHERE name=?", (name,)).fetchone()
                if (row["revision"] if row else 0) != expected:
                    self._conn.execute("ROLLBACK")
                    return None
                self._conn.execute("INSERT OR REPLACE INTO household_workspace (name, revision, state) VALUES (?,?,?)", (name, expected + 1, json.dumps(state)))
                if not owner_active():
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
            return expected + 1

    def save_health_goals(self, expected: int, goals: list[dict[str, str]], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> int:
        """SCR-03: replace the owner's goals in one transaction at the revision that was read, under the caller's commit gate."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT revision FROM household_workspace WHERE name=?", ("health_goals",)).fetchone()
                if (row["revision"] if row else 0) != expected:
                    raise StoreError("conflict")
                self._conn.execute(
                    "INSERT OR REPLACE INTO household_workspace (name, revision, state) VALUES (?,?,?)",
                    ("health_goals", expected + 1, json.dumps({"goals": goals})),
                )

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return expected + 1
            finally:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")

    def saved_portfolio(self) -> tuple[int, bytes | None]:
        """Return the saved portfolio revision and document, with the document None when none is stored."""
        with self._lock:
            row = self._conn.execute("SELECT revision, document FROM saved_portfolio WHERE slot=1").fetchone()
            return (0, None) if row is None else (int(row["revision"]), row["document"])

    def change_saved_portfolio(self, expected: int, document: bytes | None, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> int:
        """Replace the saved portfolio if the expected revision matches and the change is permitted."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                revision, original = self.saved_portfolio()
                if revision != expected:
                    raise StoreError("conflict")
                if document != original:
                    revision += 1
                    self._conn.execute(
                        "INSERT INTO saved_portfolio (slot, revision, document) VALUES (1,?,?) "
                        "ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision, document=excluded.document",
                        (revision, document),
                    )

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return revision
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def finance_for_review(self) -> tuple[list[Record], dict[str, tuple[str | None, int]]]:
        """Return the finance records and per-identity review state for review, read in one transaction."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                return [item.record for item in self.in_domain(MONEY_DOMAIN)], self._bill_links()
            finally:
                self._conn.execute("ROLLBACK")  # read-only snapshot

    def _finance_ledger(self) -> FinanceLedger:
        notes = {
            r["item_id"]: (r["decision"] or "", r["record_id"], r["evidence"], int(r["revision"]))
            for r in self._conn.execute("SELECT * FROM finance_review_notes")
        }
        return [item.record for item in self.in_domain(MONEY_DOMAIN)], self._bill_links(), notes

    def finance_ledger(self) -> FinanceLedger:
        """UC-017: the Finance records, bill links and review decisions of one moment."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                return self._finance_ledger()
            finally:
                self._conn.execute("ROLLBACK")  # read-only snapshot

    def change_finance_review(self, plan: Callable[..., FinanceChange], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> None:
        """One review decision, worked out and written in one transaction, so it acts only on the records it was checked against."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._apply_finance_change(plan(*self._finance_ledger()))

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def _apply_finance_change(self, change: FinanceChange) -> None:
        if change.kind == "duplicate":
            self._mark_finance_duplicate(change.target, change.record_id)
        elif change.kind == "bill":
            self._link_bill(change.target, change.record_id)
        else:  # the row stays when a decision is cleared: its revision makes an older page's decision stale
            self._conn.execute(
                "INSERT INTO finance_review_notes (item_id, decision, record_id, evidence, revision) VALUES (?,?,?,?,1) "
                "ON CONFLICT(item_id) DO UPDATE SET decision=excluded.decision, record_id=excluded.record_id, evidence=excluded.evidence, revision=revision+1",
                (change.target, change.decision, change.record_id, change.evidence),
            )

    def _link_bill(self, plan: str, expense: str | None) -> None:
        self._conn.execute(
            "INSERT INTO bill_payment_links (plan_id, expense_id, revision) VALUES (?,?,1) "
            "ON CONFLICT(plan_id) DO UPDATE SET expense_id=excluded.expense_id, revision=revision+1",
            (plan, expense),
        )

    def change_bill_payment(self, request: dict[str, str], grant: str, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> dict[str, str]:
        """Apply a bill payment change under the grant, if it is permitted, in one transaction."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                result = self._change_bill_payment(request, grant)

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return result
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def _change_bill_payment(self, request: dict[str, str], grant: str) -> dict[str, str]:
        plan = request["id"]
        links = self._bill_links()
        records = [item.record for item in self.in_domain(MONEY_DOMAIN)]
        try:
            rows = planned_bills(records, transactions(records), links=links, grant=grant).get("planned_bills", [])
        except CalcError:
            raise StoreError("conflict") from None
        found: dict[str, str] = next((row for row in rows if row.get("plan_id") == plan), {})
        if found.get("payment_review") != request["payment_review"]:
            raise StoreError("conflict")
        previous = links.get(plan, (None, 0))[0]
        candidate = found.get("matching_expense_id") if request["decision"] == "confirm" else None
        if (request["decision"] == "confirm" and candidate is None) or candidate == previous:
            raise StoreError("conflict")
        self._link_bill(plan, candidate)
        return {"id": plan, "payment_state": "confirmed" if candidate is not None else "not_confirmed"}

    def remove_manual_finance(self, identity: str, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> str:
        """Only an unedited owner-created Finance entry is removable here. Keep its reversible history and block resurrection by retry."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                status = self._remove_manual_finance(identity)

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return status
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _remove_manual_finance(self, identity: str) -> str:
        row = self._conn.execute("SELECT * FROM records WHERE record_id=? AND domain=?", (identity, MONEY_DOMAIN)).fetchone()
        origin = self._conn.execute("SELECT origin FROM history WHERE record_id=? AND version=1", (identity,)).fetchone()
        if row is None or origin is None or origin["origin"] != "owner_finance_entry":
            raise StoreError("not_found")
        current = _stored(row)
        if current.deleted:
            return "already_removed"
        edited = self._conn.execute("SELECT 1 FROM history WHERE record_id=? AND version>1 AND origin!=? LIMIT 1", (identity, DUPLICATE_ORIGIN)).fetchone()
        if edited is not None or self._repeats_of(identity):  # an original with confirmed repeats stays, or they could not be counted (UC-L23)
            raise StoreError("conflict")
        self._write_rows("delete", _dump(current.record), current.record, True, current.version + 1, "owner_finance_remove")
        return "removed"

    def erase(self, record_id: str, domain: str) -> None:
        """Erase for good (GDPR Art. 17): the record's content leaves `records` and `history`, and the rows that point at it or hold its
        content in this store are removed. Only an id, a domain and a time stay in `erased_records` as the receipt. Never undoable.
        The derived index is a separate file: the caller clears it after this commit (`MailIndex.forget`); a scan reconciles it if interrupted."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._erase_rows(record_id, domain)
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _erase_rows(self, record_id: str, domain: str) -> None:
        if self._conn.execute("SELECT 1 FROM erased_records WHERE record_id=?", (record_id,)).fetchone() is not None:
            raise StoreError("already_erased")
        row = self._conn.execute("SELECT domain FROM records WHERE record_id=?", (record_id,)).fetchone()
        if row is None or row["domain"] != domain:
            raise StoreError("not_found")
        self._conn.execute("DELETE FROM records WHERE record_id=?", (record_id,))
        self._conn.execute("DELETE FROM history WHERE record_id=?", (record_id,))
        self._conn.execute("DELETE FROM record_origins WHERE record_id=?", (record_id,))
        self._conn.execute("DELETE FROM finance_review_notes WHERE record_id=?", (record_id,))
        self._conn.execute("UPDATE bill_payment_links SET expense_id=NULL WHERE expense_id=?", (record_id,))
        self._conn.execute("INSERT INTO erased_records (record_id, domain, erased_at) VALUES (?,?,?)", (record_id, domain, self._clock().isoformat()))

    def _repeats_of(self, identity: str) -> bool:
        rows = self._conn.execute("SELECT fields FROM records WHERE domain=? AND deleted=0", (MONEY_DOMAIN,))
        return any(json.loads(row["fields"]).get(DUPLICATE_OF) == identity for row in rows)

    def mark_finance_duplicate(self, identity: str, original: str | None, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> str:
        """UC-L23: the owner says `identity` repeats `original` (None takes that back). Both records stay; only the mark changes, in one transaction."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                status = self._mark_finance_duplicate(identity, original)

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
                return status
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _live_finance(self, identity: str) -> Stored:
        row = self._conn.execute("SELECT * FROM records WHERE record_id=? AND domain=? AND deleted=0", (identity, MONEY_DOMAIN)).fetchone()
        if row is None:
            raise StoreError("not_found")
        return _stored(row)

    def _mark_finance_duplicate(self, identity: str, original: str | None) -> str:
        current = self._live_finance(identity)
        marked = current.record.fields.get(DUPLICATE_OF, "")
        if original is None:
            if not marked:
                return "already_cleared"
            after = _without_duplicate_mark(current.record)
        else:
            if marked == original:
                return "already_marked"
            first = self._live_finance(original)
            # one level only: neither record may already repeat another, and the repeat may not itself be somebody's original
            if identity == original or marked or first.record.fields.get(DUPLICATE_OF) or self._repeats_of(identity):
                raise StoreError("conflict")
            try:
                repeat, kept = all_transactions([current.record, first.record])  # both must be money moving
            except (ValueError, KeyError, ArithmeticError):
                raise StoreError("conflict") from None
            if repeat.identity != kept.identity:
                raise StoreError("conflict")
            record = current.record
            after = Record(identity, record.domain, record.date, record.title, {**record.fields, DUPLICATE_OF: original})
        self._check(after)
        self._write_rows("update", _dump(current.record), after, False, current.version + 1, DUPLICATE_ORIGIN)
        return "cleared" if original is None else "marked"

    def set_document_ref(self, record_id: str, domain: str, reference: str, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> None:
        """UC-057: attach (or with "" remove) one record's stored original, in one transaction under the caller's commit gate."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                current = self.get(record_id, domain=domain)
                record = current.record
                fields = {name: value for name, value in record.fields.items() if name != DOCUMENT_REF}
                if reference:
                    fields[DOCUMENT_REF] = reference
                if fields != record.fields:
                    after = Record(record_id, record.domain, record.date, record.title, fields)
                    self._check(after)
                    self._write_rows("update", _dump(record), after, False, current.version + 1, "owner_document_link")

                def commit() -> None:
                    self._conn.execute("COMMIT")

                if not commit_if_permitted(commit):
                    raise StoreError("source_denied")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def create(self, record: Record, origin: str = "owner") -> int:
        """Returns the history sequence number of the change (for undo)."""
        self._check(record)
        with self._lock:
            if self._conn.execute("SELECT 1 FROM records WHERE record_id=?", (record.record_id,)).fetchone():
                raise StoreError("exists")
            self._check_project_dependencies(record)
            return self._write("create", None, record, False, 1, origin)

    def snapshot_before_migration(self) -> Path:
        """Write an encrypted copy of this store beside it before a migration writes (UC-L18); verify it opens and holds the same record count."""
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = self._path.with_name(f"{self._path.stem}.pre-migration-{stamp}{self._path.suffix}")
        # Created here at 0600 with O_EXCL, so the copy is never readable by others and a name already in use is never reused (audit nit: no window at the umask mode).
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        try:
            with self._lock:
                live = self._conn.execute("SELECT count(*) FROM records").fetchone()[0]
                self._conn.execute("VACUUM INTO ?", (str(target),))  # same SQLCipher key; SQLite writes into the empty file we created
            copy = connect(target, self._key)
            try:
                copied = copy.execute("SELECT count(*) FROM records").fetchone()[0]
            finally:
                copy.close()
            if copied != live:
                raise StoreError("snapshot_verify_failed")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target

    def create_reviewed_projects(self, records: list[Record], authorized: Callable[[], bool]) -> list[int]:
        """Create the reviewed project records if the authority still allows it, returning their sequence numbers."""
        for record in records:
            self._check(record)
            if record.domain != "projects":
                raise StoreError("wrong_domain")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                written = []
                for item in records:
                    if not authorized():
                        raise StoreError("approval_state_changed")
                    if self._conn.execute("SELECT 1 FROM records WHERE record_id=?", (item.record_id,)).fetchone():
                        raise StoreError("exists")
                    self._check_project_dependencies(item)
                    written.append(self._write_rows("create", None, item, False, 1, "legacy_projects_import"))
                if not authorized():
                    raise StoreError("approval_state_changed")
                self._conn.execute("COMMIT")
                return written
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _checked_project_group(self, sequences: list[int]) -> list[tuple[Any, Stored]]:
        if not sequences or len(set(sequences)) != len(sequences):
            raise StoreError("nothing_to_undo")
        result = []
        for seq in sequences:
            row = self._undoable_history(seq)
            current = self.get(row["record_id"], domain="projects")
            if row["op"] != "create" or row["origin"] != "legacy_projects_import":
                raise StoreError("conflict")
            result.append((row, current))
        ids = {record.record.record_id for _, record in result}
        if any(item.record.fields.get("blocked_by") in ids for item in self.in_domain("projects")):
            raise StoreError("conflict")
        return result

    def can_undo_reviewed_projects(self, sequences: list[int]) -> bool:
        """Return whether the reviewed project group with these sequence numbers can still be undone."""
        with self._lock:
            try:
                self._checked_project_group(sequences)
            except StoreError:
                return False
            return True

    def undo_reviewed_projects(self, sequences: list[int], receipt: str | None = None) -> None:
        """Undo a reviewed project group by its sequence numbers, recording the receipt when one is given."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for row, item in self._checked_project_group(sequences):
                    seq = self._write_rows("undo_create", row["after"], item.record, True, item.version + 1, "owner")
                    self._conn.execute("UPDATE history SET undone=1 WHERE seq IN (?,?)", (row["seq"], seq))
                if receipt is not None:
                    self._conn.execute("UPDATE receipts SET undone=1 WHERE action_id=?", (receipt,))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def update(
        self,
        record_id: str,
        expected_version: int,
        *,
        title: str | None = None,
        date: str | None = None,
        fields: dict[str, str] | None = None,
        origin: str = "owner",
        domain: str | None = None,
    ) -> int:
        """Update a record if its version matches the expected version, recording the change in the history."""
        with self._lock:
            current = self.get(record_id, domain=domain)
            if current.version != expected_version:
                raise StoreError("conflict")
            merged = {**current.record.fields, **(fields or {})}
            try:
                after = Record(record_id, current.record.domain, date or current.record.date, title or current.record.title, merged)
            except RecordError:
                raise StoreError("invalid") from None
            self._check(after)
            self._check_project_dependencies(after)

            def confirm(_seq: int) -> None:
                saved = self.get(record_id, domain=domain)
                if saved.version != current.version + 1 or saved.record != after:
                    raise StoreError("conflict")

            check = confirm if fields and {"packing_checklist", "itinerary_plan"} & fields.keys() else None
            return self._write("update", _dump(current.record), after, False, current.version + 1, origin, also=check)

    def delete(self, record_id: str, expected_version: int, origin: str = "owner", *, domain: str | None = None) -> int:
        """Soft delete: the record is hidden and stays in the history, and undo restores it."""
        with self._lock:
            current = self.get(record_id, domain=domain)
            if current.version != expected_version:
                raise StoreError("conflict")
            return self._write("delete", _dump(current.record), current.record, True, current.version + 1, origin)

    def _undoable_history(self, seq: int) -> Any:
        row = self._conn.execute("SELECT * FROM history WHERE seq=?", (seq,)).fetchone()
        if row is None or row["undone"]:
            raise StoreError("nothing_to_undo")
        latest = self._conn.execute("SELECT max(seq) FROM history WHERE record_id=? AND undone=0", (row["record_id"],)).fetchone()[0]
        if latest != seq:
            raise StoreError("conflict")  # something changed it after this change: undo would guess
        return row

    def undo_available(self, seq: int) -> bool:
        """Return whether the change at this sequence number can be undone."""
        with self._lock:
            try:
                self._undoable_history(seq)
            except StoreError:
                return False
            return True

    def undo(self, seq: int, origin: str = "owner", receipt: str | None = None) -> int:
        """Reverse exactly the change `seq`, if it is the record's latest change and not already undone. The reversal, both history marks and, with
        `receipt`, that action receipt's undone mark are ONE transaction (UC-L14): an interruption leaves all of it or none of it."""
        with self._lock:
            row = self._undoable_history(seq)
            current = self.get(row["record_id"], include_deleted=True)
            if row["before"] is None:  # undoing a create hides the record (it stays in the history)
                after, deleted, op = current.record, True, "undo_create"
            else:
                after, deleted = _load(row["before"])
                op = "undo_" + row["op"]

            if not deleted:
                self._check_project_dependencies(after)  # a later edit to another project can make an old relation unsafe

            def marks(new_seq: int) -> None:
                self._conn.execute("UPDATE history SET undone=1 WHERE seq IN (?,?)", (seq, new_seq))
                if receipt is not None:
                    self._conn.execute("UPDATE receipts SET undone=1 WHERE action_id=?", (receipt,))

            return self._write(op, row["after"], after, deleted, current.version + 1, origin, also=marks)


def _without_owner_links(record: Record) -> Record:
    """The record as its source gave it: without the owner's duplicate mark or attached document."""
    bare = _without_duplicate_mark(record)
    fields = {name: value for name, value in bare.fields.items() if name != DOCUMENT_REF}
    return Record(bare.record_id, bare.domain, bare.date, bare.title, fields)


def _without_duplicate_mark(record: Record) -> Record:
    fields = {name: value for name, value in record.fields.items() if name != DUPLICATE_OF}
    return Record(record.record_id, record.domain, record.date, record.title, fields)


OWN_RECORD_SOURCES = {  # what the owner wrote into Atlas, under the two sources a question already knows
    "calendar": {"calendar": "Calendar event", "travel": "Trip", "commitments": "Promise"},
    "notes": {
        "notes": "Note",
        "projects": "Project",
        "inventory": "Belonging",
        "admin": "Paperwork",
        "contacts": "Contact person",
        "groceries": "Grocery shopping list item",
    },
}
OWN_WORKSPACES = {"week": "Meal plan for the week", "projects": "Household projects and quotes", "energy_rooms": "Home rooms and energy meters"}
MAX_PAGE_CHARS = 6000  # one written-out workspace; a longer one is continued on the next page of it


def _written(value: Any, name: str = "") -> list[str]:
    """A stored document as plain `name: value` lines, in its own order. Empty values are left out and nothing is worked out."""
    if isinstance(value, dict):
        return [line for key, item in value.items() for line in _written(item, f"{name} {key}".replace("_", " ").strip())]
    if isinstance(value, list):
        return [line for item in value for line in _written(item, name)]
    return [] if value in (None, "", False) else [f"{name}: {value}" if name else str(value)]


def _pages(identity: str, sender: str, day: str, title: str, value: Any) -> list[dict[str, str]]:
    """One stored document as readable messages: each page starts with what it is, so a page alone still says what its lines belong to."""
    pages: list[list[str]] = [[]]
    for line in _written(value):
        if pages[-1] and sum(len(kept) + 1 for kept in pages[-1]) + len(line) > MAX_PAGE_CHARS:
            pages.append([])
        pages[-1].append(line[:MAX_PAGE_CHARS])
    return [
        {"message_id": f"{identity}-{number}", "sender": sender, "date": day, "subject": title, "body": "\n".join([title, *lines])}
        for number, lines in enumerate(pages, 1)
        if lines
    ]


def _listing(rows: list[tuple[str, str, str]], cursor: str | None, limit: int) -> Any:
    """One page of (id, version, date) rows, newest first."""
    rows = sorted(rows, key=lambda row: (row[2], row[0]), reverse=True)
    start = int(cursor or 0)
    page = [Listed(identity, version, day or None) for identity, version, day in rows[start : start + limit]]
    return ListPage(page, str(start + limit) if start + limit < len(rows) else None)


def _version(message: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(message, sort_keys=True).encode()).hexdigest()


class OwnRecords:
    """Everything the owner wrote into Atlas outside Finance and Health, as one readable source through the same seam as Mail (`list_page`, `read`),
    newest first. Read only, straight from the edits store; it never leaves the computer. The store is asked for on each read: until it is open there
    is nothing. Goals and other saved facts are not here: they
    reach a question as saved facts, so a temporary chat still reads none of them."""

    def __init__(self, store: Callable[[], RecordStore | None], source_type: str) -> None:
        self._store, self._source, self._kinds = store, source_type, OWN_RECORD_SOURCES[source_type]

    def written(self) -> int | None:
        """The store's own count of changes, or None until it is open."""
        store = self._store()
        return None if store is None else store.written()

    def _documents(self, store: RecordStore) -> dict[str, dict[str, str]]:
        if self._source != "notes":
            return {}
        found = [page for name, title in OWN_WORKSPACES.items() for page in _pages(f"workspace-{name}", "household", "", title, store.household(name)[1])]
        heating = store.read_heating_program()
        found += _pages("workspace-heating", "household", "", "Heating program", heating)
        return {page["message_id"]: page for page in found}

    def list_page(self, cursor: str | None, limit: int) -> Any:
        """Return one page of what can be indexed, starting at the cursor."""
        store = self._store()
        if store is None:
            return ListPage([], None)
        rows = [
            (s.record.record_id, f"v{s.version}", s.record.date)
            for domain in self._kinds
            for s in store.in_domain(domain)
            if s.record.date or self._source == "notes"
        ]
        rows += [(identity, _version(page), page["date"]) for identity, page in self._documents(store).items()]
        return _listing(rows, cursor, limit)

    def read(self, message_id: str) -> dict[str, str] | None:
        """Return one record as a message that says what it is, or None if it is gone or not one of these kinds."""
        store = self._store()
        if store is None:
            return None
        try:
            record = store.get(message_id).record
        except StoreError:
            return self._documents(store).get(message_id)
        if record.domain not in self._kinds:
            return None
        message = as_message(record)
        return {**message, "body": f"{self._kinds[record.domain]}\n{message['body']}"}


class WithMonthFigures:
    """The Finance records as the chat searches them, with one page per month that states its exact totals: a question such as what was spent this
    month is answered by the sum the code made, not by the model adding up payments. The pages are worked out when read and stored nowhere else."""

    DERIVED = "month-figures-"  # how the id of a worked-out page starts: read by the chat, never counted as a record
    RECORDS = "records"  # the cursor that starts the records themselves

    def __init__(self, source: Any) -> None:
        self._source = source

    def __getattr__(self, name: str) -> Any:
        return getattr(self._source, name)

    def _figures(self) -> dict[str, dict[str, str]]:
        try:
            months = month_figures(self._source.records.values())
        except CalcError:
            return {}  # a record that cannot be counted: no total is stated
        return {
            f"{self.DERIVED}{key}": {
                "message_id": f"{self.DERIVED}{key}",
                "sender": "finance totals",
                "date": day,
                "subject": f"Spending and income {key}",
                "body": words,
            }
            for key, day, words in months
        }

    def list_page(self, cursor: str | None, limit: int) -> Any:
        """The months first, then the records in their own order."""
        if cursor is None:
            months = self._figures()
            if months:
                return ListPage([Listed(identity, _version(page), page["date"]) for identity, page in months.items()], self.RECORDS)
        return self._source.list_page(None if cursor == self.RECORDS else cursor, limit)

    def read(self, message_id: str) -> dict[str, str] | None:
        """One month's page as it is now, or one record."""
        found: dict[str, str] | None = self._figures().get(message_id) if message_id.startswith(self.DERIVED) else self._source.read(message_id)
        return found


class StoredRecords:
    """A durable record SOURCE over the store: it presents one domain's records through the same seam as Mail (`list_page`, `read`), newest first, so the guarded index can take them in, and it accepts
    records for a migration (`put`: create or, if the id exists with different content, refuse as a conflict). Deleted records are not listed."""

    def __init__(self, store: RecordStore, domain: str) -> None:
        self._store, self.domain = store, domain
        self.written = store.written

    @property
    def records(self) -> dict[str, Record]:
        """Return this domain's live records keyed by record identifier."""
        return {s.record.record_id: s.record for s in self._store.in_domain(self.domain)}

    def owner_wellness_plan(self, draft: dict[str, Any] | None, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> dict[str, Any]:
        """Return or save the owner's wellness plan, which is only available in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.wellness_plan(draft, commit_if_permitted)

    def health_goals(self) -> tuple[int, list[dict[str, str]]]:
        """Return the health goals and their revision, which is only available in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        revision, state = self._store.household("health_goals")
        return revision, [] if state is None else state["goals"]

    def save_health_goals(self, expected: int, goals: list[dict[str, str]], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> int:
        """Save the health goals if the expected revision matches and the change is permitted, in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.save_health_goals(expected, goals, commit_if_permitted)

    def owner_medication_log(self, before: str | None = None) -> dict[str, Any]:
        """Return one page of the owner's medication log, in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.medication_log(before)

    def owner_medication_entries(self, ids: list[str]) -> list[dict[str, Any]]:
        """Return the owner's medication log entries with the given identifiers, in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.medication_entries(ids)

    def change_owner_medication_log(self, entry: dict[str, Any], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> str:
        """Apply a change to the owner's medication log if it is permitted, in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.change_medication_log(entry, commit_if_permitted)

    def import_owner_health(
        self,
        records: list[Record],
        commit_if_permitted: Callable[[Callable[[], None]], bool],
        *,
        origin: str = "owner_health_csv",
        origins: dict[str, str] | None = None,
    ) -> int:
        """Import the owner's health records together, in the health domain."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.import_owner_rows(records, commit_if_permitted, domain=HEALTH_DOMAIN, origin=origin, origins=origins)

    def owner_record_origin(self, record_id: str) -> tuple[bool, str | None, str | None]:
        """UC-018: (live record exists, its recorded source locator as JSON or None, its source label)."""
        if self.domain != HEALTH_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.record_origin(record_id, HEALTH_DOMAIN)

    def import_legacy_finance(self, records: list[Record], validate_before_commit: Callable[[], bool]) -> int:
        """Import legacy finance records together after the validation check passes, in the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")

        def confirm(commit: Callable[[], None]) -> bool:
            if not validate_before_commit():
                return False
            commit()
            return True

        return self._store.import_owner_rows(records, confirm, domain=MONEY_DOMAIN, origin="legacy_finance_migration")

    def add_owner_finance(self, record: Record, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> int:
        """Add an owner finance record if the change is permitted, in the money domain; return its sequence."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.import_owner_rows([record], commit_if_permitted, domain=MONEY_DOMAIN, origin="owner_finance_entry")

    def import_bank_statement(self, records: list[Record], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> int:
        """FIN-03: an owner-chosen bank statement's rows, in one consent-bound transaction; exact duplicates are skipped."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.import_owner_rows(records, commit_if_permitted, domain=MONEY_DOMAIN, origin="bank_statement_import")

    def saved_portfolio(self) -> tuple[int, bytes | None]:
        """Return the saved portfolio revision and document, in the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.saved_portfolio()

    def change_saved_portfolio(self, expected: int, document: bytes | None, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> int:
        """Replace the saved portfolio if the revision matches and the change is permitted, in the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.change_saved_portfolio(expected, document, commit_if_permitted)

    def finance_for_review(self) -> tuple[list[Record], dict[str, tuple[str | None, int]]]:
        """Return the finance records and their review state for review, in the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.finance_for_review()

    def finance_ledger(self) -> FinanceLedger:
        """Return the finance ledger for the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.finance_ledger()

    def change_finance_review(self, plan: Callable[..., FinanceChange], commit_if_permitted: Callable[[Callable[[], None]], bool]) -> None:
        """Apply a finance review change built by the plan callable, if it is permitted, in the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        self._store.change_finance_review(plan, commit_if_permitted)

    def change_bill_payment(self, request: dict[str, str], grant: str, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> dict[str, str]:
        """Apply a bill payment change under the grant, if it is permitted, in the money domain."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.change_bill_payment(request, grant, commit_if_permitted)

    def document_ref(self, record_id: str) -> str:
        """Return the document reference stored on a record, or an empty string when there is none."""
        return self._store.get(record_id, domain=self.domain).record.fields.get(DOCUMENT_REF, "")

    def set_document_ref(self, record_id: str, reference: str, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> None:
        """Set the document reference on a record if the change is permitted."""
        self._store.set_document_ref(record_id, self.domain, reference, commit_if_permitted)

    def mark_finance_duplicate(self, identity: str, original: str | None, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> str:
        """Mark a finance record as a duplicate of an original, if the change is permitted."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.mark_finance_duplicate(identity, original, commit_if_permitted)

    def erase_owner_record(self, record_id: str) -> None:
        """GDPR Art. 17 for Finance and Health records: the store's rows. The caller then clears the derived index (`MailIndex.forget`)."""
        if self.domain not in RESTRICTED_ERASE_DOMAINS:
            raise StoreError("wrong_domain")
        self._store.erase(record_id, self.domain)

    def remove_owner_finance(self, identity: str, commit_if_permitted: Callable[[Callable[[], None]], bool]) -> str:
        """Remove a finance record for the owner, if the change is permitted."""
        if self.domain != MONEY_DOMAIN:
            raise StoreError("wrong_domain")
        return self._store.remove_manual_finance(identity, commit_if_permitted)

    def put(self, record: Record) -> None:
        """Store a migrated record, translating store errors into record errors."""
        try:
            self._store.create(record, origin="migration")
        except StoreError as error:
            if error.code != "exists":
                raise
            self._restore_rolled_back(record.record_id)  # a retry after a rolled-back import brings back what the rollback took away, and nothing else
            if self._store.get(record.record_id).record != record:
                raise

    def _restore_rolled_back(self, record_id: str) -> bool:
        """Undo a deletion that was made by a migration rollback (and only that): the history says who deleted it."""
        last = self._store.history(record_id)[-1]
        if last["op"] != "delete" or last["origin"] != "migration_rollback" or last["undone"]:
            return False
        self._store.undo(last["seq"], origin="migration")
        return True

    def remove(self, record_id: str) -> None:
        """Take back a record this import created (soft: the history keeps it, as for every delete). Used only to roll a failed import back."""
        try:
            self._store.delete(record_id, self._store.get(record_id).version, origin="migration_rollback")
        except StoreError:
            return

    def list_page(self, cursor: str | None, limit: int) -> Any:
        """Return one page of this domain's records that can be indexed, starting at the cursor."""
        rows = [(s.record.record_id, f"v{s.version}", s.record.date) for s in self._store.in_domain(self.domain) if self._can_index(s.record)]
        rows += [(identity, _version(page), page["date"]) for identity, page in self._documents().items()]
        return _listing(rows, cursor, limit)

    def _documents(self) -> dict[str, dict[str, str]]:
        """What the owner keeps beside the records of this domain: the medication log, health goals and wellness plan, or the saved portfolio."""
        pages: list[dict[str, str]] = []
        if self.domain == HEALTH_DOMAIN:
            before: str | None = None
            while True:
                log = self._store.medication_log(before)
                for entry in log["entries"]:
                    pages += _pages(
                        f"medication-{entry['id']}",
                        "medication log",
                        entry["recorded_at"],
                        f"Medication taken: {entry['name']}",
                        {"taken at": entry["recorded_at"], "note": entry["note"]},
                    )
                if not log["has_earlier"]:
                    break
                before = log["entries"][-1]["id"]
            goals = self._store.household("health_goals")[1]
            pages += _pages("health-goals", "health goals", "", "Health goals", (goals or {}).get("goals"))
            plan = self._store.wellness_plan(None, lambda _commit: False)
            pages += _pages("wellness-plan", "wellness plan", "", "Meal and fitness plan", {"meals": plan["meals"], "fitness": plan["fitness"]})
        elif self.domain == MONEY_DOMAIN:
            document = self._store.saved_portfolio()[1]
            if document is not None:
                pages += _pages("portfolio", "saved portfolio", "", "Investment portfolio holdings", document.decode("utf-8", "replace").splitlines())
        return {page["message_id"]: page for page in pages}

    def read(self, message_id: str) -> dict[str, str] | None:
        """Return a stored record in this domain as a message, or None if it is missing or in another domain."""
        try:
            record = self._store.get(message_id).record
            return as_message(record) if record.domain == self.domain and self._can_index(record) else None
        except StoreError:
            return self._documents().get(message_id)

    @staticmethod
    def _can_index(record: Record) -> bool:
        # Amount/title/archive metadata never becomes model evidence; records without a date have no index chronology at all.
        return record.fields.get("kind") != "historical_document" or bool(record.date)
