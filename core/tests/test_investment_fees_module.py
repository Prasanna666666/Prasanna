"""Owner-supplied fee scenarios (atlas_core.investment_fees): exact, one currency, not a forecast."""

from datetime import date

import pytest

from atlas_core.investment_fees import compare_fees
from atlas_core.investment_snapshot import Holding, SnapshotError, allocation_snapshot

DAY = date(2026, 12, 12)


def snapshot(value=100_000):
    return allocation_snapshot([Holding("p1", "acct", "pie", "fund-a", "EUR", value, DAY)], DAY, {"fund-a": 10_000})


def scenario(**over):
    raw = {"years": 1, "gross_return_bps": 0, "current_fee_bps": 100, "alternative_fee_bps": 50}
    raw.update(over)
    return raw


def test_the_fee_difference_is_computed_exactly_after_the_same_gross_change():
    result = compare_fees(scenario(), snapshot())
    assert (result.starting_minor, result.current_minor, result.alternative_minor) == (100_000, 99_000, 99_500)
    assert result.alternative_delta_minor == 500


def test_an_unknown_field_is_refused():
    with pytest.raises(SnapshotError):
        compare_fees(scenario(extra=1), snapshot())


def test_a_zero_value_portfolio_is_refused():
    with pytest.raises(SnapshotError):
        compare_fees(scenario(), snapshot(value=0))
