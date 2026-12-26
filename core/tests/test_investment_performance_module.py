"""Time-weighted portfolio return (atlas_core.investment_performance): every flow accounted for, nothing imputed."""

from datetime import date

import pytest

from atlas_core.investment_performance import time_weighted
from atlas_core.investment_snapshot import Holding, SnapshotError, allocation_snapshot

START, END = date(2026, 12, 1), date(2026, 12, 12)


def snapshot(total):
    return allocation_snapshot([Holding("p1", "acct", "pie", "fund-a", "EUR", total, END)], END, {"fund-a": 10_000})


def period(**over):
    row = {"start": START.isoformat(), "end": END.isoformat(), "opening_minor": 100_000, "before_flow_minor": 110_000, "external_flow_minor": 0}
    row.update(over)
    return row


def test_a_ten_percent_gain_with_no_external_flow_is_a_1000_bps_return():
    result = time_weighted([period()], snapshot(110_000))
    assert result.return_bps == 1_000
    assert result.net_external_flow_minor == 0 and result.period_count == 1


def test_a_chain_that_does_not_reconcile_to_the_valuation_is_refused():
    with pytest.raises(SnapshotError):
        time_weighted([period()], snapshot(99_999))


def test_a_deposit_is_counted_as_a_flow_not_as_profit():
    result = time_weighted([period(external_flow_minor=5_000, before_flow_minor=110_000, opening_minor=100_000)], snapshot(115_000))
    assert result.deposited_minor == 5_000
    assert result.value_change_excluding_flows_minor == 10_000
