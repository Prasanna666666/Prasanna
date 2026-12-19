"""Explicit synthetic valuations only; no broker or real investment activity."""

from dataclasses import replace
from datetime import date

import pytest

from atlas_core.investment_snapshot import Holding, SnapshotError, allocation_snapshot

DAY = date(2026, 12, 12)


def holding(position, pie, instrument, value, currency="EUR"):
    return Holding(position, "sandbox-account", pie, instrument, currency, value, DAY)


def test_pies_combine_distinct_positions_and_do_not_double_count_the_same_export():
    one = holding("first", "pie-a", "fund-a", 30_000)
    rows = [one, holding("second", "pie-b", "fund-a", 20_000), holding("third", "pie-c", "fund-b", 40_000), holding("cash", "pie-c", "CASH", 10_000), one]
    result = allocation_snapshot(rows, DAY, {"fund-a": 6_000, "fund-b": 3_000, "CASH": 500, "fund-c": 500})
    assert result.total_minor == 100_000 and result.reporting_currency == "EUR" and result.priced_on == DAY
    by_id = {entry.instrument_id: entry for entry in result.exposures}
    assert (by_id["fund-a"].value_minor, by_id["fund-a"].actual_bps, by_id["fund-a"].difference_bps) == (50_000, 5_000, 1_000)
    assert len(by_id["fund-a"].sources) == 2
    assert (by_id["fund-c"].value_minor, by_id["fund-c"].actual_bps, by_id["fund-c"].difference_bps) == (0, 0, 500)
    assert sum(entry.target_bps for entry in result.exposures) == 10_000


def test_a_mixed_currency_report_never_invents_combined_value_or_exposure():
    rows = [holding("a", "pie", "fund", 20_000), holding("b", "pie", "fund", 15_000, "USD")]
    result = allocation_snapshot(rows, DAY, {"fund": 10_000})
    assert result.status == "missing_fx" and result.total_minor is None and result.reporting_currency is None
    assert result.totals_by_currency == {"EUR": 20_000, "USD": 15_000}
    assert all(x.actual_bps is None and x.difference_bps is None for x in result.exposures)


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"value_minor": -1}, "invalid_valuation"),
        ({"priced_on": date(2026, 12, 11)}, "inconsistent_valuation_date"),
        ({"currency": "eur"}, "invalid_valuation"),
    ],
)
def test_incomparable_or_invalid_valuations_refuse_instead_of_guessing(changes, code):
    with pytest.raises(SnapshotError, match=code):
        allocation_snapshot([replace(holding("first", "pie", "fund", 1), **changes)], DAY)


def test_conflicting_duplicates_and_invalid_targets_refuse():
    one = holding("a", "pie", "fund", 100)
    with pytest.raises(SnapshotError, match="conflicting_position"):
        allocation_snapshot([one, replace(one, value_minor=101)], DAY)
    with pytest.raises(SnapshotError, match="invalid_target"):
        allocation_snapshot([one], DAY, {"fund": 9_999})
