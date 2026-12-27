"""The website's own Health, Finance and Travel pages, on this computer (owner decision 21 Dec 2026, amended: the Core route is dropped for the website; nothing leaves this computer).

Health and Finance read the files that scripts/export_local_records.py writes (plain-records/health.json and money.json), sealed with the website's
cache key. A plain file from an earlier export is written back sealed when the website starts with its key. Their summaries are computed by the same pure functions the Core uses (health_calc.summarise, finance_calc). A missing or invalid file means "not connected", never an invented figure.
Travel takes the values typed into the form and computes the comparison with trip_compare, which keeps nothing.
"""

from __future__ import annotations

import json
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atlas_cache_box

from atlas_core.finance_calc import MONEY_DOMAIN, by_month, currencies, transactions
from atlas_core.health_calc import HEALTH_DOMAIN, summarise
from atlas_core.records import Record, RecordError
from atlas_core.trip_compare import compare_trips

HEALTH_PATH = "/v1/health/summary"
FINANCE_PATH = "/v1/finance/summary"
TRAVEL_PATH = "/v1/travel/compare"
REFUSED = (OSError, ValueError, KeyError, TypeError, RuntimeError, RecordError)
FILES = {HEALTH_DOMAIN: "health.json", MONEY_DOMAIN: "money.json"}


def _sealed(value: object) -> bool:
    return isinstance(value, dict) and set(value) == {"v", "nonce", "ct"}


def seal_earlier_exports(folder: Path) -> None:
    """PRD-O02: a plain copy left by an earlier export is sealed where it lies, for Health as well, which the website never shows. Nothing is
    changed without the key; a file that is not JSON, is a link or cannot be written is left as it is."""
    if atlas_cache_box.locked():
        return
    for name in FILES.values():
        path = folder / name
        with suppress(OSError, ValueError):
            if path.is_symlink():
                continue
            value = json.loads(path.read_text(encoding="utf-8"))
            if not _sealed(value):
                atlas_cache_box.save_json(path, name, value)


def load_export(folder: Path, domain: str) -> list[Record] | None:
    """The owner's records for one domain, or None when the file is missing, not valid, or sealed and not openable with this computer's key."""
    path = folder / FILES[domain]
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        if _sealed(rows):
            rows = atlas_cache_box.load_json(path, path.name)
        elif atlas_cache_box.locked():
            return None  # PRD-O02: a plain copy from an earlier export is never shown in clear without the website key
        records = [Record(row["record_id"], row["domain"], row["date"], row["title"], row["fields"]) for row in rows]
    except REFUSED:
        return None
    return records if all(r.domain == domain for r in records) else None


def health_payload(records: list[Record]) -> dict[str, Any] | None:
    """Build the health payload from the records, or None when they are refused."""
    try:
        measures = summarise(records)
    except REFUSED:
        return None
    return {"state": "ready" if records else "empty", "reading_count": len(records), "measures": measures, "computed_by_code": True}


def finance_payload(records: list[Record]) -> dict[str, Any] | None:
    """Build the finance payload from the records, or None when they are refused."""
    try:
        txs = transactions(records)
        codes = currencies(txs)
        months = [{"month": month, "expenses": str(total)} for month, total in sorted(by_month(txs).items())]
    except REFUSED:
        return None
    currency = codes[0] if len(codes) == 1 else ("mixed" if codes else "EUR")
    return {
        "state": "ready" if txs else "empty",
        "currency": currency,
        "transaction_count": len(txs),
        "months": months,
        "computed_by_code": True,
    }


class ExportedRecords:
    """The website's Health, Finance and Travel answers. fetch and post return the JSON the pages read, or None (not connected)."""

    def __init__(self, health: list[Record] | None, money: list[Record] | None) -> None:
        self._health, self._money = health, money

    def fetch(self, path: str) -> dict[str, Any] | None:
        # R8-HLT-01 / G-021: the signed path serves Health only under a current owner grant (api.py _restricted_summary, service.health_summary).
        # This fallback has no grant source (the Core's designation store is not readable here, and an export is a stale copy that
        # cannot see a revocation), so it refuses Health: the page shows not connected. health_payload is kept for a grant-checked caller.
        # R10 finding (Finance): an export is a stale copy that cannot see a Core withdrawal, so Finance is refused here too,
        # the same decision as Health. The page shows not connected until the Core link is up.
        """Return None for every read: a local export cannot show owner grants or revocations."""
        return None

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """Create a travel record from a local post, but only for the travel path."""
        if path != TRAVEL_PATH:
            return None
        try:
            value = compare_trips(json.dumps(body).encode())
        except REFUSED:
            return None
        return value if isinstance(value, dict) else None


def open_exports(folder: Path | None) -> ExportedRecords:
    """Read the exports from the folder, if one was given. Without a folder, Health and Finance say not connected and Travel still works."""
    if folder is None:
        return ExportedRecords(None, None)
    seal_earlier_exports(folder)
    return ExportedRecords(None, load_export(folder, MONEY_DOMAIN))  # Health is never read here (R8-HLT-01: no Core grant)
