"""A read-only provider snapshot. Exact historical quotes; never a trade or inferred live tick."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from .booking_quote import QUOTE_CURRENCIES
from .investment_snapshot import Holding, SnapshotError, allocation_snapshot, unique_holdings

_MAX_ROWS = 250
_MAX_VALUE = 10**12
_MAX_TIMESPAN = timedelta(days=31)
_RECENT = timedelta(hours=24)
_COVERAGE = frozenset({"complete", "partial"})
_POS_FIELDS = frozenset({"position_id", "account_id", "pie_id", "instrument_id", "currency", "value_minor"})
_QUOTE_FIELDS = frozenset({"instrument_id", "currency", "unit_price_minor", "observed_at"})
_SNAPSHOT_FIELDS = frozenset({"captured_at", "coverage", "positions", "prices"})
_REF = re.compile(r"[A-Za-z0-9._:-]{1,100}")


def _values(raw: dict[str, Any], exact_fields: frozenset[str]) -> tuple[str, str, int]:
    if raw.keys() != exact_fields:
        raise SnapshotError("invalid_shape")
    symbol, currency = raw.get("instrument_id"), raw.get("currency")
    units = raw.get("value_minor") if exact_fields == _POS_FIELDS else raw.get("unit_price_minor")
    if not isinstance(symbol, str) or not _REF.fullmatch(symbol) or not isinstance(currency, str) or currency not in QUOTE_CURRENCIES:
        raise SnapshotError("unsupported_instrument_or_currency")
    if type(units) is not int or not 0 <= units <= _MAX_VALUE:
        raise SnapshotError("invalid_amount")
    return symbol, currency, units


def _instant(raw: object, now: datetime) -> datetime:
    if not isinstance(raw, str) or len(raw) > 40:  # noqa: PLR2004 - a bounded wire timestamp
        raise SnapshotError("invalid_date")
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        raise SnapshotError("invalid_date") from None
    if when.utcoffset() is None or when > now or when < now - _MAX_TIMESPAN:
        raise SnapshotError("invalid_date")
    return when.astimezone(UTC)


def _position(raw: object, captured: datetime) -> Holding:
    if not isinstance(raw, dict):
        raise SnapshotError("invalid_holding")
    symbol, currency, amount = _values(raw, _POS_FIELDS)
    identifiers = [raw[k] for k in ("position_id", "account_id", "pie_id")]
    if not all(isinstance(part, str) and _REF.fullmatch(part) for part in identifiers):
        raise SnapshotError("invalid_identifier")
    return Holding(identifiers[0], identifiers[1], identifiers[2], symbol, currency, amount, captured.date())


def _prices(raw_prices: list[object], captured: datetime, held: set[tuple[str, str]]) -> dict[tuple[str, str], tuple[int, str]]:
    result: dict[tuple[str, str], tuple[int, str]] = {}
    for raw in raw_prices:
        if not isinstance(raw, dict):
            raise SnapshotError("invalid_quote")
        symbol, currency, price = _values(raw, _QUOTE_FIELDS)
        code = (symbol, currency)
        if code not in held:
            continue  # never list prices for unrelated instruments
        when = _instant(raw.get("observed_at"), captured)
        exact = (price, when.isoformat())
        if code in result and result[code] != exact:
            raise SnapshotError("conflicting_quote")
        result[code] = exact
    return result


def summarize(raw: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """Summarise a connected portfolio report, marking it complete only when its coverage says so."""
    try:
        if raw.keys() != _SNAPSHOT_FIELDS or not isinstance(raw.get("coverage"), str) or raw["coverage"] not in _COVERAGE:
            raise SnapshotError("invalid_shape")
        if any(not isinstance(raw.get(field), list) or len(raw[field]) > _MAX_ROWS for field in ("positions", "prices")):
            raise SnapshotError("too_many_rows")
        captured = _instant(raw["captured_at"], now)
        holdings = unique_holdings((_position(row, captured) for row in raw["positions"]), captured.date())
        result = allocation_snapshot(holdings, captured.date())
        prices = _prices(raw["prices"], captured, {(row.instrument_id, row.currency) for row in holdings})
    except (SnapshotError, OverflowError):
        return {"status": "unavailable"}
    complete = raw["coverage"] == "complete"
    watch = []
    for line in result.exposures:
        price = prices.get((line.instrument_id, line.currency))
        watch.append(
            {
                "instrument": line.instrument_id,
                "currency": line.currency,
                "value_minor": line.value_minor,
                "share_bps": line.actual_bps if complete else None,
                "lots": len(line.sources),
                "unit_price_minor": price[0] if price else None,
                "price_observed_at": price[1] if price else None,
            }
        )
    return {
        "status": "reported",
        "captured_at": captured.isoformat(),
        "coverage": raw["coverage"],
        "stale": now - captured > _RECENT,
        "instruments": watch,
        "totals_by_currency": result.totals_by_currency if complete else {},
    }
