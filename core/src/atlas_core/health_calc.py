"""Exact Health summaries by code (Stage 5; G-021: the local model may read authorised Health data, but every figure it is given or may state is computed here, never by the model).

Values are `Decimal` (no float anywhere). Readings are grouped by (measure, unit) and never converted between units. Each reading says whether it was `measured` (by a device or the owner) or
`estimated`; a reading with no label is shown as `unlabelled`, never promoted to measured. An average is rounded half-up to two places and labelled as rounded. Nothing here gives medical advice,
diagnoses, or reaches a network.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .records import Record
from .rules import load_rules

HEALTH_DOMAIN = next(
    name for name, schema in load_rules().raw["records"].items() if schema.get("numbers")
)  # the one domain whose records carry measured numbers: named by the policy data, not here
TWO_PLACES = Decimal("0.01")
RECORD_DAY_LENGTH = 10
BASES = ("measured", "estimated", "unlabelled")
KNOWN_SOURCES = {"Apple Health export": "apple_health_export", "Owner CSV": "owner_csv", "Owner entry": "owner_entry"}
Reading = tuple[str, Decimal, str, str | None]


def utc_recorded_date(raw: str) -> str:
    """Compare exact instants in UTC; a recorded calendar day never invents a time."""
    if len(raw) == RECORD_DAY_LENGTH:
        return raw
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if value.utcoffset() is not None:
            return value.astimezone(UTC).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        pass
    return raw[:10]


def _reported_reading(row: Reading) -> dict[str, str]:
    date, value, basis, source = row
    return {"date": date[:10], "value": _plain(value), "basis": basis, **({"source": source} if source is not None else {})}


def boundaries(rows: list[Reading]) -> dict[str, Any]:
    """Return the boundaries of a series of readings: the first and last days and the values at them."""
    first, last = rows[0], rows[-1]
    if first[0][:10] == last[0][:10]:
        return {"state": "insufficient_dates"}
    for endpoint in (first, last):
        if any(row[0][:10] == endpoint[0][:10] and row[1:] != endpoint[1:] for row in rows):
            return {"state": "ambiguous"}
    return {"state": "recorded_change", "first": _reported_reading(first), "change": _plain(last[1] - first[1])}


def _plain(value: Decimal) -> str:
    """A decimal as plain digits, never in exponent form."""
    return format(value, "f")


def summarise(records: Iterable[Record]) -> list[dict[str, Any]]:
    """One entry per (measure, unit): how many readings, the latest, the exact minimum and maximum, the rounded average, and how many were measured, estimated or unlabelled."""
    groups: dict[tuple[str, str], list[Reading]] = defaultdict(list)
    newest: dict[tuple[str, str], tuple[str, str]] = {}  # (date, record id) of the reading reported as latest
    for r in records:
        if r.domain != HEALTH_DOMAIN:
            continue
        key, when = (r.fields["measure"], r.fields["unit"]), utc_recorded_date(r.date)
        if key not in newest or when >= newest[key][0]:  # the same tie rule as the stable sort below: the later record wins
            newest[key] = (when, r.record_id)
        groups[key].append(
            (
                when,
                Decimal(r.fields["value"]),
                r.fields.get("basis", "unlabelled"),
                KNOWN_SOURCES.get(r.fields.get("source", "")),
            )
        )
    out = []
    for (measure, unit), rows in sorted(groups.items()):
        rows.sort(key=lambda row: row[0])
        values = [v for _d, v, _b, _s in rows]
        mean = (sum(values, Decimal(0)) / len(values)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        out.append(
            {
                "measure": measure,
                "unit": unit,
                "count": len(rows),
                "latest": _reported_reading(rows[-1]),
                "latest_record_id": newest[(measure, unit)][1],
                "trend": boundaries(rows),
                "minimum": _plain(min(values)),
                "maximum": _plain(max(values)),
                "average": _plain(mean),
                "average_is_rounded": True,
                "bases": {b: sum(1 for _d, _v, x, _s in rows if x == b) for b in BASES},
            }
        )
    return out
