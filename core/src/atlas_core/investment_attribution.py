"""Reconcile explicitly supplied portfolio cash events without mistaking missing data for zero."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from .investment_performance import Performance
from .investment_snapshot import SnapshotError

MAX_EVENTS = 500
MAX_EVENT = 10**12
_FIELDS = {"event_id", "on", "currency", "kind", "minor"}
_KINDS = ("retained_income", "charged_fee", "withheld_tax")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")


@dataclass(frozen=True)
class Attribution:
    """Attribution of an investment result over a period, with its currency and start date."""

    currency: str
    start: str
    end: str
    event_count: int
    retained_income_minor: int | None
    charged_fee_minor: int | None
    withheld_tax_minor: int | None
    net_known_minor: int
    unattributed_change_minor: int


def _validated_event(raw: Any, history: Performance, seen: set[str]) -> tuple[str, str, int]:
    if not isinstance(raw, dict) or set(raw) != _FIELDS:
        raise SnapshotError("invalid_attribution_event")
    identifier, when, kind, minor = (raw[key] for key in ("event_id", "on", "kind", "minor"))
    if not isinstance(identifier, str) or not _ID.fullmatch(identifier) or identifier in seen:
        raise SnapshotError("duplicate_or_invalid_attribution_event")
    if not isinstance(when, str) or not _DATE.fullmatch(when) or not history.start < when <= history.end or raw["currency"] != history.currency:
        raise SnapshotError("unaligned_attribution_event")
    # ISO lexical order is exact only for valid civil dates; reject unknown ones.
    try:
        date.fromisoformat(when)
    except ValueError:
        raise SnapshotError("unaligned_attribution_event") from None
    if kind not in _KINDS or type(minor) is not int or not 0 < minor <= MAX_EVENT:
        raise SnapshotError("invalid_attribution_event")
    return identifier, kind, minor


def attributed_change(raw: Any, history: Performance | None) -> Attribution:
    """Describe known events already reflected in the valuations. Never add them to returns a second time."""
    if history is None or not isinstance(raw, list) or not 1 <= len(raw) <= MAX_EVENTS:
        raise SnapshotError("invalid_attribution")
    totals: dict[str, int] = {}
    seen: set[str] = set()
    for row in raw:
        identifier, kind, minor = _validated_event(row, history, seen)
        seen.add(identifier)
        totals[kind] = totals.get(kind, 0) + minor
    known = totals.get("retained_income", 0) - totals.get("charged_fee", 0) - totals.get("withheld_tax", 0)
    return Attribution(
        history.currency,
        history.start,
        history.end,
        len(seen),
        totals.get("retained_income"),
        totals.get("charged_fee"),
        totals.get("withheld_tax"),
        known,
        history.value_change_excluding_flows_minor - known,
    )
