"""Private, read-only proof of an archived statement's exact row membership."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .records import Record

_STATEMENT_HASH = re.compile(r"[a-f0-9]{64}\Z")
_ACCOUNT = re.compile(r"(?=.*[0-9])[A-Za-z0-9]{4,40}\Z")
_MAX_STATEMENTS = 500
_MAX_SOURCE_NAME = 240
_MAX_ROWS_PER_STATEMENT = 20_000
_MAX_TOTAL_PROOF_ROWS = 100_000
_STATEMENT_PROOF_COLUMNS = frozenset({"sha256", "name", "account", "currency", "found", "added", "status", "issues"})


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}


def _candidate_statements(db: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    if not _columns(db, "statement_files") >= _STATEMENT_PROOF_COLUMNS:
        return {}
    count = db.execute("SELECT COUNT(*) FROM statement_files").fetchone()[0]
    if count > _MAX_STATEMENTS:
        return {}
    candidates = list(db.execute("SELECT sha256, name, account, currency, found, added, status, issues FROM statement_files"))
    names = Counter(row["name"] for row in candidates)
    return {row["name"]: row for row in candidates if _eligible_statement(row, names)}


def _eligible_statement(row: sqlite3.Row, names: Counter[Any]) -> bool:
    """A verified, unambiguously named statement whose recorded row count is a usable proof."""
    return (
        isinstance(row["name"], str)
        and 1 <= len(row["name"]) <= _MAX_SOURCE_NAME
        and row["name"].isprintable()
        and names[row["name"]] == 1
        and isinstance(row["sha256"], str)
        and _STATEMENT_HASH.fullmatch(row["sha256"]) is not None
        and isinstance(row["account"], str)
        and _ACCOUNT.fullmatch(row["account"]) is not None
        and row["status"] == "verified"
        and row["issues"] in ("", "[]")
        and type(row["found"]) is int
        and row["added"] == row["found"]
        and row["found"] >= 1  # over the per-statement limit is handled by _source_members (counted as unlinked), not dropped here
    )


def _source_members(db: sqlite3.Connection, keys: set[str]) -> tuple[dict[str, list[Any]], set[str], bool]:
    """(members per statement, statements whose members were over the per-statement limit, whether the scan finished within its total limit)."""
    matches: dict[str, list[Any]] = defaultdict(list)
    overflow: set[str] = set()
    examined = 0
    for row in db.execute("SELECT id, source, account FROM transactions"):
        source = row["source"]
        if isinstance(source, str) and source in keys:
            examined += 1
            if examined > _MAX_TOTAL_PROOF_ROWS:
                return {}, set(keys), False  # never imply complete archived membership from a bounded partial scan
            if len(matches[source]) < _MAX_ROWS_PER_STATEMENT:
                matches[source].append(row)
            else:
                overflow.add(source)  # counted, never silently dropped: that statement gets no proof
    return dict(matches), overflow, True


def _matches_statement(statement: Record, transaction: Record, currency: str) -> bool:
    fields = transaction.fields
    return (
        fields.get("kind") in {"expense", "income", "legacy_transfer", "legacy_refund"}
        and fields.get("currency") == currency
        and statement.fields["period_start"] <= transaction.date <= statement.fields["period_end"]
    )


def statement_members_digest(rows: list[Record]) -> str:
    """Return the digest of the statement member rows, sorted and encoded in a fixed way."""
    wire = sorted(
        (row.record_id, row.date, row.fields["currency"], row.fields.get("legacy_direction", row.fields["kind"]), row.fields["amount"]) for row in rows
    )
    return hashlib.sha256(json.dumps(wire, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()


def bind_statement_memberships(db: sqlite3.Connection, records: list[Record]) -> list[Record]:
    """Bind only unambiguous exact reviewed source rows, without saving account numbers or filenames."""
    return bind_statement_memberships_counted(db, records)[0]


def _statement_proof(wire: Mapping[str, Any] | sqlite3.Row, members: list[Any], by_id: Mapping[str, Record]) -> dict[str, dict[str, str]] | None:
    """The field additions that bind one archived statement and its member rows, or None when any part of the proof does not match."""
    identity = "legacy-stmt-" + wire["sha256"]
    statement = by_id.get(identity)
    if statement is None or wire["currency"] != statement.fields["currency"] or len(members) != wire["found"]:
        return None
    ids = ["legacy-tx-" + str(row["id"]) for row in members]
    if len(set(ids)) != len(ids) or any(row["account"] != wire["account"] for row in members):
        return None
    if not all(row in by_id and _matches_statement(statement, by_id[row], wire["currency"]) for row in ids):
        return None
    additions = {
        identity: {
            "legacy_statement_row_count": str(len(ids)),
            "legacy_statement_members_sha256": statement_members_digest([by_id[row] for row in ids]),
        }
    }
    additions.update((row, {"legacy_statement_ref": identity}) for row in ids)
    return additions


def bind_statement_memberships_counted(db: sqlite3.Connection, records: list[Record]) -> tuple[list[Record], int]:
    """As bind_statement_memberships, and how many archived statements could not be proven because a limit was passed.
    Those statements get no proof: the count is reported, never silent."""
    if not {"source", "account"} <= _columns(db, "transactions"):
        return records, 0
    if not _columns(db, "statement_files") >= _STATEMENT_PROOF_COLUMNS:
        return records, 0
    total = db.execute("SELECT COUNT(*) FROM statement_files").fetchone()[0]
    if total > _MAX_STATEMENTS:
        return records, total  # too many statements to prove any of them within the limit
    statements = _candidate_statements(db)
    if not statements:
        return records, 0
    members_by_source, overflow, complete = _source_members(db, set(statements))
    if not complete:
        return records, len(statements)
    by_id = {record.record_id: record for record in records}
    additions: dict[str, dict[str, str]] = {}
    for source, members in members_by_source.items():
        if source in overflow:
            continue
        proof = _statement_proof(statements[source], members, by_id)
        if proof is not None:
            additions.update(proof)
    bound = [replace(record, fields=dict(record.fields) | additions[record.record_id]) if record.record_id in additions else record for record in records]
    return bound, len(overflow)
