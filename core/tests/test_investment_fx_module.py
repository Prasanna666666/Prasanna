"""Owner-supplied same-date FX assumptions (atlas_core.investment_fx): explicit, rounded per position."""

from datetime import date

import pytest

from atlas_core.investment_fx import apply_fx
from atlas_core.investment_snapshot import Holding, SnapshotError

DAY = date(2026, 12, 12)


def usd_holding(value=10_000):
    return Holding("p1", "acct", "pie", "fund-usd", "USD", value, DAY)


def fx(as_of=None, rates=None):
    as_of = DAY.isoformat() if as_of is None else as_of
    if rates is None:
        rates = [{"currency": "USD", "reporting_minor": 92, "original_minor": 100, "source": "owner_entry"}]
    return {"as_of": as_of, "reporting_currency": "EUR", "rates": rates}


def test_a_usd_position_is_converted_once_with_the_stated_rate_rounded_half_up():
    converted, assumptions = apply_fx(fx(), [usd_holding()], DAY, 10**12)
    assert converted[0].currency == "EUR" and converted[0].value_minor == 9_200
    assert assumptions.reporting_currency == "EUR"


def test_rates_dated_for_another_day_are_refused():
    with pytest.raises(SnapshotError):
        apply_fx(fx(as_of="2026-12-11"), [usd_holding()], DAY, 10**12)


def test_a_rate_for_a_currency_not_held_is_refused():
    rates = [{"currency": "GBP", "reporting_minor": 1, "original_minor": 1, "source": "owner_entry"}]
    with pytest.raises(SnapshotError):
        apply_fx(fx(rates=rates), [usd_holding()], DAY, 10**12)
