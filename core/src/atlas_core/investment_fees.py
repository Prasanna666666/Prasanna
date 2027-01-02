"""Exact single-currency, owner-supplied fee scenarios. A scenario is not a forecast or a trade."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .investment_snapshot import AllocationSnapshot, SnapshotError

BPS = 10_000
MAX_YEARS = 40
MAX_FEE_BPS = 2_000
MAX_MINOR = 9_000_000_000_000_000
FIELDS = ("years", "gross_return_bps", "current_fee_bps", "alternative_fee_bps")


@dataclass(frozen=True)
class FeeScenario:
    """A fee scenario: the currency, the number of years and the fee terms."""

    currency: str
    years: int
    gross_return_bps: int
    current_fee_bps: int
    alternative_fee_bps: int
    starting_minor: int
    no_fee_minor: int
    current_minor: int
    alternative_minor: int
    alternative_delta_minor: int


def _integer(raw: Any, minimum: int, maximum: int) -> int:
    if type(raw) is not int or not minimum <= raw <= maximum:
        raise SnapshotError("invalid_fee_scenario")
    return raw


def _minor(value: Fraction) -> int:
    """Round positive minor units half-up once, at the end of the projection."""
    result = (2 * value.numerator + value.denominator) // (2 * value.denominator)
    if not 0 <= result <= MAX_MINOR:
        raise SnapshotError("fee_scenario_out_of_range")
    return result


def compare_fees(raw: Any, allocation: AllocationSnapshot) -> FeeScenario:
    """Apply the same gross change every year; deduct each plan's fee after that change. No deposits, taxes or FX."""
    if not isinstance(raw, dict) or set(raw) != set(FIELDS) or len(allocation.totals_by_currency) != 1:
        raise SnapshotError("invalid_fee_scenario")
    years = _integer(raw["years"], 1, MAX_YEARS)
    gross = _integer(raw["gross_return_bps"], -BPS, BPS)
    current = _integer(raw["current_fee_bps"], 0, MAX_FEE_BPS)
    alternative = _integer(raw["alternative_fee_bps"], 0, MAX_FEE_BPS)
    currency, starting = next(iter(allocation.totals_by_currency.items()))
    if starting <= 0:
        raise SnapshotError("invalid_fee_scenario")
    no_fee = starting * Fraction(BPS + gross, BPS) ** years
    baseline = _minor(no_fee * Fraction(BPS - current, BPS) ** years)
    proposed = _minor(no_fee * Fraction(BPS - alternative, BPS) ** years)
    return FeeScenario(currency, years, gross, current, alternative, starting, _minor(no_fee), baseline, proposed, proposed - baseline)
