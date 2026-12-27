"""Exact reconciliation of two owner-selected transaction lists; no inference, retention, or account actions."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date
from typing import Any

from .investment_preview import _unique_pairs
from .investment_snapshot import SnapshotError

TOKEN = re.compile(r"[A-Za-z0-9._-]{1,80}")
CURRENCY = re.compile(r"[A-Z]{3}")
MAX_ROWS = 250
MAX_MINOR = 10**12
FIELDS = {"id", "booked_on", "currency", "amount_minor", "reference"}
Key = tuple[str, str, int, str]


def _group(rows: Any, today: date) -> dict[Key, list[str]]:
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise SnapshotError("invalid_statement")
    grouped: dict[Key, list[str]] = defaultdict(list)
    ids: set[str] = set()
    for item in rows:
        try:
            identity, key = _transaction(item, today)
        except (ValueError, TypeError):
            raise SnapshotError("invalid_statement") from None
        if identity in ids:
            raise SnapshotError("duplicate_transaction")
        ids.add(identity)
        grouped[key].append(identity)
    return grouped


def _transaction(row: Any, today: date) -> tuple[str, Key]:
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError
    identity, stamp, currency, amount, reference = (row[k] for k in ("id", "booked_on", "currency", "amount_minor", "reference"))
    if not isinstance(identity, str) or not TOKEN.fullmatch(identity) or not isinstance(reference, str) or not TOKEN.fullmatch(reference):
        raise ValueError
    if not isinstance(currency, str) or not CURRENCY.fullmatch(currency) or type(amount) is not int or not 0 < abs(amount) <= MAX_MINOR:
        raise ValueError
    when = date.fromisoformat(stamp)
    if when > today or stamp != when.isoformat():
        raise ValueError
    return identity, (stamp, currency, amount, reference)


def _classify(left: dict[Key, list[str]], right: dict[Key, list[str]]) -> dict[str, Any]:
    matched: list[dict[str, str]] = []
    only_statement: list[str] = []
    only_ledger: list[str] = []
    ambiguous: list[dict[str, Any]] = []
    for key in sorted(left.keys() | right.keys()):
        bank, atlas = sorted(left.get(key, [])), sorted(right.get(key, []))
        if not bank:
            only_ledger.extend(atlas)
        elif not atlas:
            only_statement.extend(bank)
        elif len(bank) == len(atlas) == 1:
            matched.append({"statement_id": bank[0], "ledger_id": atlas[0]})
        else:
            ambiguous.append({"statement_ids": bank, "ledger_ids": atlas})
    return {"matched": matched, "only_statement": only_statement, "only_ledger": only_ledger, "ambiguous": ambiguous}


def reconcile_statement(document: bytes, today: date) -> dict[str, Any]:
    """Reconcile a bank statement document against the owner's records as of today, and return the result."""
    try:
        raw = json.loads(document, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise SnapshotError("invalid_statement") from None
    if not isinstance(raw, dict) or set(raw) != {"statement", "ledger"}:
        raise SnapshotError("invalid_statement")
    return _classify(_group(raw["statement"], today), _group(raw["ledger"], today))
