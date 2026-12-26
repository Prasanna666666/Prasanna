"""One-time allocation of an explicitly selected synthetic portfolio on the signed local API."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from conftest import World
from test_api import Harness

from atlas_core.contracts import validate

PATH = "/v1/finance/portfolio/preview"
SNAPSHOT = {
    "version": 1,
    "priced_on": "2026-12-12",
    "positions": [{"position_id": "lot-01", "account_id": "synthetic-portfolio-account", "pie_id": "pie-01", "instrument_id": "fund-a", "currency": "EUR", "value_minor": 1234}],
    "target_bps": {"fund-a": 10000},
}  # fmt: skip


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, [])
    w.clock.now = datetime(2026, 12, 13, tzinfo=UTC)
    return w


def test_signed_owner_preview_returns_a_dated_allocation_without_retaining_holdings(world):
    h = Harness(world)
    validate("PortfolioPreviewRequest", SNAPSHOT, "1.1")
    status, payload = h.json("POST", PATH, SNAPSHOT, version="1.1")
    assert status == 200 and payload["priced_on"] == "2026-12-12" and payload["status"] == "priced_snapshot"
    assert payload["total_minor"] == 1234 and payload["reporting_currency"] == "EUR"
    first = payload["exposures"][0]
    assert first["actual_bps"] == first["target_bps"] == 10000 and first["difference_bps"] == 0
    assert first["sources"] == [["synthetic-portfolio-account", "pie-01", "lot-01"]]
    status, blank = h.json("POST", PATH, {**SNAPSHOT, "positions": []}, version="1.1")
    assert status == 200 and blank["status"] == "empty" and blank["exposures"] == []
    assert "synthetic-portfolio-account" not in repr(world.lines)
    assert world.store.conversations() == []


def test_portfolio_preview_refuses_unapproved_clients_and_keeps_version_one_unchanged(world):
    owner = Harness(world)
    assert owner.json("POST", PATH, SNAPSHOT, version="1.1", sign=False)[0] == 401
    assert Harness(world, owner=False).json("POST", PATH, SNAPSHOT, version="1.1")[0] == 403
    assert owner.json("POST", PATH, SNAPSHOT, version="1.0")[0] == 404


@pytest.mark.parametrize(
    "raw",
    [
        b'{"version":1,"version":2,"priced_on":"2026-12-12","positions":[]}',
        b"x" * (64 * 1024 + 1),
        json.dumps({**SNAPSHOT, "priced_on": "2026-12-14"}).encode(),
        json.dumps({**SNAPSHOT, "unknown": "synthetic-portfolio-account"}).encode(),
    ],
)
def test_invalid_snapshot_is_rejected_without_echoing_its_contents(world, raw):
    response = Harness(world).call("POST", PATH, raw, version="1.1")
    assert response.status == 400
    assert b"synthetic-portfolio-account" not in response.body
    assert "synthetic-portfolio-account" not in repr(world.lines)


def test_missing_fx_is_explicit_and_never_treated_as_zero(world):
    another = {**SNAPSHOT["positions"][0], "position_id": "lot-02", "currency": "GBP"}
    status, payload = Harness(world).json("POST", PATH, {**SNAPSHOT, "positions": [*SNAPSHOT["positions"], another]}, version="1.1")
    assert status == 200 and payload["status"] == "missing_fx"
    assert payload["totals_by_currency"] == {"EUR": 1234, "GBP": 1234}
    assert payload["total_minor"] is None and payload["reporting_currency"] is None
    assert all(row["actual_bps"] is None and row["target_bps"] is None for row in payload["exposures"])


PERIODS = [
    {"start": "2026-10-12", "end": "2026-11-12", "opening_minor": 1000, "before_flow_minor": 1100, "external_flow_minor": 100},
    {"start": "2026-11-12", "end": "2026-12-12", "opening_minor": 1200, "before_flow_minor": 1234, "external_flow_minor": 0},
]


def test_owner_can_preview_time_weighted_return_without_counting_a_deposit_as_profit(world):
    body = {**SNAPSHOT, "performance_periods": PERIODS}
    validate("PortfolioPreviewRequest", body, "1.1")
    status, result = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 200 and result["total_minor"] == 1234
    assert result["performance"] == {
        "start": "2026-10-12",
        "end": "2026-12-12",
        "currency": "EUR",
        "period_count": 2,
        "return_bps": 1312,  # 1.10 × 1234/1200 − 1, not the 23.4% raw change in value.
        "net_external_flow_minor": 100,
        "deposited_minor": 100,
        "withdrawn_minor": 0,
        "value_change_excluding_flows_minor": 134,
    }
    assert world.store.conversations() == [] and "synthetic-portfolio-account" not in repr(world.lines)
    assert "performance" not in Harness(world).json("POST", PATH, SNAPSHOT, version="1.1")[1]


@pytest.mark.parametrize("change", [{"opening_minor": 1199}, {"start": "2026-11-13"}, {"before_flow_minor": 1233}, {"end": "2026-12-14"}])
def test_unreconciled_history_is_refused_without_an_estimated_return(world, change):
    body = {**SNAPSHOT, "performance_periods": [PERIODS[0], {**PERIODS[1], **change}]}
    status, result = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 400 and "performance" not in result


def test_deposit_alone_is_not_profit_but_a_later_loss_is_negative(world):
    last = {**SNAPSHOT, "positions": [{**SNAPSHOT["positions"][0], "value_minor": 990}]}
    periods = [
        {**PERIODS[0], "before_flow_minor": 1000},
        {**PERIODS[1], "opening_minor": 1100, "before_flow_minor": 990},
    ]
    status, result = Harness(world).json("POST", PATH, {**last, "performance_periods": periods}, version="1.1")
    assert status == 200 and result["performance"]["return_bps"] == -1000
    assert result["performance"]["net_external_flow_minor"] == 100


def test_portfolio_performance_refuses_mixed_currencies(world):
    foreign = {**SNAPSHOT["positions"][0], "position_id": "lot-02", "currency": "GBP"}
    body = {**SNAPSHOT, "performance_periods": PERIODS, "positions": [*SNAPSHOT["positions"], foreign]}
    assert Harness(world).json("POST", PATH, body, version="1.1")[0] == 400


def test_concentration_counts_unique_lots_and_labels_only_direct_overlap(world):
    prototype = SNAPSHOT["positions"][0]
    overlap = [{**prototype, "value_minor": 250}, {**prototype, "position_id": "lot-02", "pie_id": "another", "value_minor": 150}]
    other = [{**prototype, "position_id": f"other-{i}", "instrument_id": f"fund-{i}", "value_minor": 100} for i in range(6)]
    status, result = Harness(world).json("POST", PATH, {**SNAPSHOT, "positions": [*overlap, overlap[0], *other]}, version="1.1")
    assert status == 200 and result["total_minor"] == 1000
    assert result["concentration"] == {
        "largest_instruments": ["fund-a"],
        "largest_share_bps": 4000,
        "top_five_share_bps": 8000,
        "instruments_across_pies": ["fund-a"],
    }
    foreign = {**other[0], "currency": "GBP"}
    status, mixed = Harness(world).json("POST", PATH, {**SNAPSHOT, "positions": [*overlap, foreign]}, version="1.1")
    assert status == 200 and "concentration" not in mixed


def test_fee_comparison_is_signed_and_refuses_to_guess_currency_conversion(world):
    owner = Harness(world)
    fees = {"years": 5, "gross_return_bps": 700, "current_fee_bps": 100, "alternative_fee_bps": 30}
    body = {**SNAPSHOT, "fee_scenario": fees}
    validate("PortfolioPreviewRequest", body, "1.1")
    status, data = owner.json("POST", PATH, body, version="1.1")
    assert status == 200 and data["fee_scenario"]["currency"] == "EUR"
    validate("PortfolioPreviewResponse", data, "1.1")
    scenario = data["fee_scenario"]
    assert scenario["no_fee_minor"] > scenario["alternative_minor"] > scenario["current_minor"]
    assert scenario["alternative_delta_minor"] == scenario["alternative_minor"] - scenario["current_minor"]
    another = {**SNAPSHOT["positions"][0], "position_id": "lot-02", "currency": "GBP"}
    assert owner.json("POST", PATH, {**body, "positions": [*body["positions"], another]}, version="1.1")[0] == 400


BENCHMARK = {
    "label": "Synthetic total return",
    "currency": "EUR",
    "start": "2026-10-12",
    "end": "2026-12-12",
    "opening_level": 1000,
    "closing_level": 1150,
}


def test_benchmark_compares_only_aligned_user_supplied_total_return_levels(world):
    body = {**SNAPSHOT, "performance_periods": PERIODS, "benchmark": BENCHMARK}
    status, result = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 200 and result["benchmark"] == {
        "label": BENCHMARK["label"],
        "return_bps": 1500,
        "portfolio_minus_bps": -188,
    }
    assert world.store.conversations() == [] and BENCHMARK["label"] not in repr(world.lines)


@pytest.mark.parametrize("change", [{"start": "2026-10-13"}, {"currency": "USD"}, {"opening_level": 0}, {"label": "   "}, {"closing_level": True}])
def test_benchmark_refuses_incomparable_or_invalid_input(world, change):
    body = {**SNAPSHOT, "performance_periods": PERIODS, "benchmark": {**BENCHMARK, **change}}
    status, result = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 400 and "benchmark" not in result and BENCHMARK["label"] not in repr(result)


def test_benchmark_without_portfolio_history_does_not_invent_performance(world):
    status, result = Harness(world).json("POST", PATH, {**SNAPSHOT, "benchmark": BENCHMARK}, version="1.1")
    assert status == 400 and "performance" not in result


def test_deposit_and_withdrawal_totals_are_separate_from_snapshot_value_change(world):
    body = {
        **SNAPSHOT,
        "performance_periods": [
            PERIODS[0],
            {**PERIODS[1], "before_flow_minor": 1274, "external_flow_minor": -40},
        ],
    }
    status, result = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 200
    report = result["performance"]
    assert (report["deposited_minor"], report["withdrawn_minor"], report["net_external_flow_minor"]) == (100, 40, 60)
    assert report["value_change_excluding_flows_minor"] == 174


def test_owner_only_fund_overlap_keeps_undisclosed_weights_unknown_and_does_not_retain_them(world):
    first = {**SNAPSHOT["positions"][0], "value_minor": 6000}
    second = {**first, "position_id": "lot-02", "instrument_id": "fund-b", "value_minor": 4000}
    direct = {**first, "position_id": "lot-03", "instrument_id": "fixture-shared", "value_minor": 2000}
    raw = {
        **SNAPSHOT,
        "positions": [first, second, direct],
        "fund_compositions": {
            "fund-a": {"priced_on": SNAPSHOT["priced_on"], "weights_bps": {"fixture-shared": 2500, "only-a": 5000}},
            "fund-b": {"priced_on": SNAPSHOT["priced_on"], "weights_bps": {"fixture-shared": 5000, "only-b": 2500}},
        },
    }
    h = Harness(world)
    validate("PortfolioPreviewRequest", raw, "1.1")
    status, result = h.json("POST", PATH, raw, version="1.1")
    assert status == 200 and result["total_minor"] == 12000
    assert result["fund_overlap"] == {
        "fund_value_bps": 8333,
        "disclosed_value_bps": 6250,
        "overlapping_count": 1,
        "rows": [{"instrument_id": "fixture-shared", "fund_ids": ["fund-a", "fund-b"], "known_bps": 2917}],
    }
    validate("PortfolioPreviewResponse", result, "1.1")
    assert Harness(world, owner=False).json("POST", PATH, raw, version="1.1")[0] == 403
    cross_currency = {**raw, "positions": [first, {**second, "currency": "GBP"}, direct]}
    status, result = h.json("POST", PATH, cross_currency, version="1.1")
    assert status == 200 and result["status"] == "missing_fx" and "fund_overlap" not in result
    assert "fixture-shared" not in repr(world.lines) and not world.store.conversations()
    for invalid in (
        {"priced_on": "2026-12-11", "weights_bps": {"fixture-shared": 5000}},
        {"priced_on": SNAPSHOT["priced_on"], "weights_bps": {"fixture-shared": 5001, "other": 5000}},
        {"priced_on": SNAPSHOT["priced_on"], "weights_bps": {"fund-a": 1000}},
    ):
        wrong = {**raw, "fund_compositions": {**raw["fund_compositions"], "fund-b": invalid}}
        assert h.json("POST", PATH, wrong, version="1.1")[0] == 400


_ATTR_EVENTS = [
    {"event_id": "retained-01", "on": "2026-11-01", "currency": "EUR", "kind": "retained_income", "minor": 44},
    {"event_id": "fee-01", "on": "2026-12-12", "currency": "EUR", "kind": "charged_fee", "minor": 5},
]


def test_attribution_does_not_count_known_income_twice_or_turn_an_unknown_tax_into_zero(world):
    body = {**SNAPSHOT, "performance_periods": PERIODS, "performance_attribution": _ATTR_EVENTS}
    owner = Harness(world)
    status, snapshot = owner.json("POST", PATH, body, version="1.1")
    assert status == 200
    assert snapshot["performance"]["return_bps"] == 1312
    assert snapshot["attribution"] == {
        "currency": "EUR",
        "start": "2026-10-12",
        "end": "2026-12-12",
        "event_count": 2,
        "retained_income_minor": 44,
        "charged_fee_minor": 5,
        "withheld_tax_minor": None,
        "net_known_minor": 39,
        "unattributed_change_minor": 95,
    }
    assert Harness(world, owner=False).json("POST", PATH, body, version="1.1")[0] == 403
    assert "retained-01" not in repr(world.lines) and world.store.conversations() == []


@pytest.mark.parametrize(
    "change",
    [
        {"on": "2026-10-12"},
        {"on": "2026-11-31"},
        {"currency": "USD"},
        {"minor": -1},
        {"kind": "deposit"},
        {"event_id": "fee-01"},
    ],
)
def test_attribution_rejects_unaligned_and_duplicate_history(world, change):
    body = {**SNAPSHOT, "performance_periods": PERIODS, "performance_attribution": [{**_ATTR_EVENTS[0], **change}, _ATTR_EVENTS[1]]}
    assert Harness(world).json("POST", PATH, body, version="1.1")[0] == 400


def test_observed_drawdown_ignores_external_flows_and_uses_actual_supplied_dates(world):
    body = {
        **SNAPSHOT,
        "positions": [{**SNAPSHOT["positions"][0], "value_minor": 1440}],
        "performance_periods": [
            {"start": "2026-09-12", "end": "2026-10-12", "opening_minor": 1000, "before_flow_minor": 1200, "external_flow_minor": 800},
            {"start": "2026-10-12", "end": "2026-11-12", "opening_minor": 2000, "before_flow_minor": 1500, "external_flow_minor": -300},
            {"start": "2026-11-12", "end": "2026-12-12", "opening_minor": 1200, "before_flow_minor": 1440, "external_flow_minor": 0},
        ],
    }
    status, result = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 200 and result["performance"]["return_bps"] == 800
    assert result["observed_drawdown"] == {"drop_bps": 2500, "peak": "2026-10-12", "trough": "2026-11-12"}
    _, increasing = Harness(world).json("POST", PATH, {**SNAPSHOT, "performance_periods": PERIODS}, version="1.1")
    assert increasing["observed_drawdown"] == {"drop_bps": 0, "peak": None, "trough": None}
    _, none = Harness(world).json("POST", PATH, SNAPSHOT, version="1.1")
    assert "observed_drawdown" not in none
    invalid = {**body, "performance_periods": [body["performance_periods"][0], {**body["performance_periods"][-1], "opening_minor": 1201}]}
    status, rejected = Harness(world).json("POST", PATH, invalid, version="1.1")
    assert status == 400 and "observed_drawdown" not in rejected


def test_owner_supplied_same_day_fx_combines_allocations_without_losing_original_totals(world):
    gbp = {**SNAPSHOT["positions"][0], "position_id": "lot-02", "instrument_id": "fund-b", "currency": "GBP", "value_minor": 101}
    fx = {
        "as_of": SNAPSHOT["priced_on"],
        "reporting_currency": "EUR",
        "rates": [{"currency": "GBP", "reporting_minor": 3, "original_minor": 2, "source": "Fixture statement"}],
    }
    body = {**SNAPSHOT, "positions": [*SNAPSHOT["positions"], gbp, gbp], "fx": fx}
    validate("PortfolioPreviewRequest", body, "1.1")
    status, data = Harness(world).json("POST", PATH, body, version="1.1")
    assert status == 200 and data["status"] == "priced_snapshot"
    assert data["reporting_currency"] == "EUR" and data["total_minor"] == 1386
    assert data["totals_by_currency"] == {"EUR": 1234, "GBP": 101}
    assert data["fx"] == {**fx, "rounding": "per_position_half_up"}
    assert [(row["currency"], row["value_minor"]) for row in data["exposures"]] == [("EUR", 1234), ("EUR", 152)]
    assert data["exposures"][1]["sources"] == [[gbp["account_id"], gbp["pie_id"], gbp["position_id"]]]
    assert "Fixture statement" not in repr(world.lines) and world.store.conversations() == []

    for invalid in (
        {**fx, "as_of": "2026-12-11"},
        {**fx, "rates": fx["rates"] * 2},
        {**fx, "rates": [{**fx["rates"][0], "currency": "USD"}]},
        {**fx, "rates": [{**fx["rates"][0], "original_minor": 0}]},
    ):
        status, data = Harness(world).json("POST", PATH, {**body, "fx": invalid}, version="1.1")
        assert status == 400 and "fx" not in data and "total_minor" not in data

    conflicting = {**gbp, "value_minor": 100}
    assert Harness(world).json("POST", PATH, {**body, "positions": [gbp, conflicting]}, version="1.1")[0] == 400
