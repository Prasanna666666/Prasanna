"""Private, read-only proof of an archived statement's exact row membership."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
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
    return {
        row["name"]: row
        for row in candidates
        if isinstance(row["name"], str)
        and 1 <= len(row["name"]) <= _MAX_SOURCE_NAME
        and row["name"].isprintable()
        and names[row["name"]] == 1
        and isinstance(row["sha256"], str)
        and _STATEMENT_HASH.fullmatch(row["sha256"])
        and isinstance(row["account"], str)
        and _ACCOUNT.fullmatch(row["account"])
        and row["status"] == "verified"
        and row["issues"] in ("", "[]")
        and type(row["found"]) is int
        and row["added"] == row["found"]
        and 1 <= row["found"] <= _MAX_ROWS_PER_STATEMENT
    }


def _source_members(db: sqlite3.Connection, keys: set[str]) -> dict[str, list[Any]]:
    matches: dict[str, list[Any]] = defaultdict(list)
    examined = 0
    for row in db.execute("SELECT id, source, account FROM transactions"):
        source = row["source"]
        if isinstance(source, str) and source in keys:
            examined += 1
            if examined > _MAX_TOTAL_PROOF_ROWS:
                return {}  # never imply complete archived membership from a bounded partial scan
            if len(matches[source]) <= _MAX_ROWS_PER_STATEMENT:
                matches[source].append(row)
    return dict(matches)


def _matches_statement(statement: Record, transaction: Record, currency: str) -> bool:
    fields = transaction.fields
    return (
        fields.get("kind") in {"expense", "income", "legacy_transfer", "legacy_refund"}
        and fields.get("currency") == currency
        and statement.fields["period_start"] <= transaction.date <= statement.fields["period_end"]
    )


def statement_members_digest(rows: list[Record]) -> str:
    wire = sorted(
        (row.record_id, row.date, row.fields["currency"], row.fields.get("legacy_direction", row.fields["kind"]), row.fields["amount"]) for row in rows
    )
    return hashlib.sha256(json.dumps(wire, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()


def bind_statement_memberships(db: sqlite3.Connection, records: list[Record]) -> list[Record]:
    """Bind only unambiguous exact reviewed source rows, without saving account numbers or filenames."""
    if not {"source", "account"} <= _columns(db, "transactions"):
        return records
    statements = _candidate_statements(db)
    if not statements:
        return records
    by_id = {record.record_id: record for record in records}
    additions: dict[str, dict[str, str]] = {}
    for source, members in _source_members(db, set(statements)).items():
        wire = statements[source]
        identity = "legacy-stmt-" + wire["sha256"]
        statement = by_id.get(identity)
        if statement is None or wire["currency"] != statement.fields["currency"] or len(members) != wire["found"]:
            continue
        ids = ["legacy-tx-" + str(row["id"]) for row in members]
        if len(set(ids)) != len(ids) or any(row["account"] != wire["account"] for row in members):
            continue
        if not all(row in by_id and _matches_statement(statement, by_id[row], wire["currency"]) for row in ids):
            continue
        additions[identity] = {
            "legacy_statement_row_count": str(len(ids)),
            "legacy_statement_members_sha256": statement_members_digest([by_id[row] for row in ids]),
        }
        additions.update((row, {"legacy_statement_ref": identity}) for row in ids)
    return [replace(record, fields=dict(record.fields) | additions[record.record_id]) if record.record_id in additions else record for record in records]
