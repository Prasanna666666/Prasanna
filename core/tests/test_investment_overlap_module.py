"""Disclosed fund overlap (atlas_core.investment_overlap): owner weights only, nothing imputed."""

from datetime import date

import pytest

from atlas_core.investment_overlap import disclosed_overlap
from atlas_core.investment_snapshot import Holding, SnapshotError, allocation_snapshot

DAY = date(2026, 12, 12)


def snapshot():
    rows = [Holding("p1", "acct", "pie", "fund-a", "EUR", 60_000, DAY), Holding("p2", "acct", "pie", "fund-b", "EUR", 40_000, DAY)]
    return allocation_snapshot(rows, DAY, {"fund-a": 6_000, "fund-b": 4_000})


def weights():
    return {
        "fund-a": {"priced_on": DAY.isoformat(), "weights_bps": {"shared-stock": 5_000, "only-a": 5_000}},
        "fund-b": {"priced_on": DAY.isoformat(), "weights_bps": {"shared-stock": 4_000, "only-b": 6_000}},
    }


def test_a_stock_held_through_two_funds_is_disclosed_once_with_its_combined_share():
    result = disclosed_overlap(weights(), snapshot())
    assert result.overlapping_count == 1
    [row] = result.rows
    assert row.instrument_id == "shared-stock" and row.fund_ids == ("fund-a", "fund-b")
    assert row.known_bps == 4_600
    assert result.fund_value_bps == 10_000


def test_weights_dated_for_another_day_are_refused():
    bad = weights()
    bad["fund-a"]["priced_on"] = "2026-12-11"
    with pytest.raises(SnapshotError):
        disclosed_overlap(bad, snapshot())
