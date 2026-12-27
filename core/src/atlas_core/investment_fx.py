"""Owner-supplied same-date FX assumptions, applied in explicit minor units."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .investment_snapshot import Holding, SnapshotError, unique_holdings

MAX_RATES = 16
MAX_RATE_TERM = 10**9
_CCY = re.compile(r"[A-Z]{3}")
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .()_-]{0,63}")


@dataclass(frozen=True)
class Rate:
    """An exchange rate from a currency into the reporting currency, in minor units."""

    currency: str
    reporting_minor: int
    original_minor: int
    source: str


@dataclass(frozen=True)
class FXAssumptions:
    """Exchange-rate assumptions: the date they are as of, the reporting currency and the rates."""

    as_of: str
    reporting_currency: str
    rates: tuple[Rate, ...]
    rounding: str = "per_position_half_up"


def _rate(item: Any) -> Rate:
    keys = {"currency", "reporting_minor", "original_minor", "source"}
    if not isinstance(item, dict) or set(item) != keys:
        raise SnapshotError("invalid_fx_rate")
    currency, upper, lower, source = (item[key] for key in ("currency", "reporting_minor", "original_minor", "source"))
    if not isinstance(currency, str) or not _CCY.fullmatch(currency) or not isinstance(source, str) or not _SOURCE.fullmatch(source):
        raise SnapshotError("invalid_fx_rate")
    if any(type(n) is not int or not 1 <= n <= MAX_RATE_TERM for n in (upper, lower)):
        raise SnapshotError("invalid_fx_rate")
    return Rate(currency, upper, lower, source)


def apply_fx(raw: Any, positions: Iterable[Holding], as_of: date, max_value: int) -> tuple[tuple[Holding, ...], FXAssumptions]:
    """Convert holdings into the reporting currency using the exchange-rate assumptions for a date."""
    fields = {"as_of", "reporting_currency", "rates"}
    if not isinstance(raw, dict) or set(raw) != fields or raw["as_of"] != as_of.isoformat():
        raise SnapshotError("unaligned_fx")
    reporting, rates = raw["reporting_currency"], raw["rates"]
    if not isinstance(reporting, str) or not _CCY.fullmatch(reporting) or not isinstance(rates, list) or not 1 <= len(rates) <= MAX_RATES:
        raise SnapshotError("invalid_fx_rate")
    holdings = unique_holdings(positions, as_of)  # reconcile original lots before conversion can round equal values together
    quotes = [_rate(entry) for entry in rates]
    by_currency = {rate.currency: rate for rate in quotes}
    if len(by_currency) != len(quotes) or set(by_currency) != {item.currency for item in holdings} - {reporting}:
        raise SnapshotError("unaligned_fx")
    converted = tuple(_convert(item, by_currency.get(item.currency), reporting, max_value) for item in holdings)
    return converted, FXAssumptions(as_of.isoformat(), reporting, tuple(sorted(quotes, key=lambda quote: quote.currency)))


def _convert(holding: Holding, rate: Rate | None, reporting: str, max_value: int) -> Holding:
    if rate is None:
        return holding
    top = holding.value_minor * rate.reporting_minor
    rounded = (2 * top + rate.original_minor) // (2 * rate.original_minor)
    if rounded > max_value:
        raise SnapshotError("fx_value_out_of_range")
    return replace(holding, currency=reporting, value_minor=rounded)
