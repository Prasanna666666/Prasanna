"""Known events already in the valuations (atlas_core.investment_attribution): described, never added twice."""

from datetime import date

import pytest

from atlas_core.investment_attribution import attributed_change
from atlas_core.investment_performance import time_weighted
from atlas_core.investment_snapshot import Holding, SnapshotError, allocation_snapshot

START, END = date(2026, 12, 1), date(2026, 12, 12)


def history(total=110_000):
    snap = allocation_snapshot([Holding("p1", "acct", "pie", "fund-a", "EUR", total, END)], END, {"fund-a": 10_000})
    return time_weighted(
        [{"start": START.isoformat(), "end": END.isoformat(), "opening_minor": 100_000, "before_flow_minor": total, "external_flow_minor": 0}],
        snap,
    )


def event(identifier, kind, minor, on="2026-12-05"):
    return {"event_id": identifier, "on": on, "currency": "EUR", "kind": kind, "minor": minor}


def test_known_income_and_fees_are_summed_into_the_net_known_figure():
    result = attributed_change([event("e1", "retained_income", 800), event("e2", "charged_fee", 300)], history())
    assert result.retained_income_minor == 800
    assert result.charged_fee_minor == 300
    assert result.net_known_minor == 500
    assert result.event_count == 2


def test_an_event_dated_outside_the_period_is_refused():
    with pytest.raises(SnapshotError):
        attributed_change([event("e1", "retained_income", 800, on="2026-11-30")], history())


def test_a_duplicate_event_id_is_refused():
    with pytest.raises(SnapshotError):
        attributed_change([event("e1", "retained_income", 1), event("e1", "charged_fee", 1)], history())
