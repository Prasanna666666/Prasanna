"""UC-054: the holdings and performance cockpit on the Finance screen, from the Core's deterministic figures and synthetic data only.

Covers reconciliation of exposures to totals, time-weighted return and drawdown, benchmark, fee scenarios, FX, disclosed overlap,
attribution, target gaps, dated as-of times, connected-holdings freshness, and that the cockpit never offers to trade or move money.
"""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_finance_web
import atlas_portfolio_cockpit as cockpit
import pytest
from conftest import KEY
from test_domains import DomainWorld

from atlas_core.investment_preview import payload, preview
from atlas_core.recordstore import RecordStore, StoredRecords

TODAY = date(2026, 12, 12)


def position(number: int, account: str, instrument: str, currency: str, value: int) -> dict:
    return {
        "position_id": f"lot-{number}",
        "account_id": account,
        "pie_id": "pie",
        "instrument_id": instrument,
        "currency": currency,
        "value_minor": value,
    }


# Synthetic and self-consistent: the periods reconcile to 9920 EUR, the converted total (6000 + 3000 + 1000 USD at 0.92).
RICH = {
    "version": 1,
    "priced_on": "2026-12-12",
    "positions": [
        position(1, "broker-a", "fund-a", "EUR", 6000),
        position(2, "broker-a", "fund-b", "EUR", 3000),
        position(3, "broker-b", "fund-c", "USD", 1000),
    ],
    "target_bps": {"fund-a": 6000, "fund-b": 3000, "fund-c": 1000},
    "fx": {
        "as_of": "2026-12-12",
        "reporting_currency": "EUR",
        "rates": [{"currency": "USD", "reporting_minor": 92, "original_minor": 100, "source": "owner entry"}],
    },
    "performance_periods": [
        {"start": "2026-12-01", "end": "2026-12-06", "opening_minor": 9000, "before_flow_minor": 9900, "external_flow_minor": 0},
        {"start": "2026-12-06", "end": "2026-12-12", "opening_minor": 9900, "before_flow_minor": 9500, "external_flow_minor": 420},
    ],
    "benchmark": {"label": "Index A", "currency": "EUR", "start": "2026-12-01", "end": "2026-12-12", "opening_level": 1000, "closing_level": 1050},
    "fund_compositions": {
        "fund-a": {"priced_on": "2026-12-12", "weights_bps": {"shared-stock": 5000, "only-a": 5000}},
        "fund-b": {"priced_on": "2026-12-12", "weights_bps": {"shared-stock": 4000, "only-b": 6000}},
    },
    "performance_attribution": [
        {"event_id": "e1", "on": "2026-12-05", "currency": "EUR", "kind": "retained_income", "minor": 80},
        {"event_id": "e2", "on": "2026-12-05", "currency": "EUR", "kind": "charged_fee", "minor": 30},
    ],
}


# A fee scenario needs one currency in the snapshot as supplied: 9920 EUR over two accounts, 10000 gross, fees 1.00% and 0.20%.
FEE = {
    "version": 1,
    "priced_on": "2026-12-12",
    "positions": [position(1, "broker-a", "fund-a", "EUR", 6000), position(2, "broker-b", "fund-b", "EUR", 3920)],
    "fee_scenario": {"years": 5, "gross_return_bps": 500, "current_fee_bps": 100, "alternative_fee_bps": 20},
}


def rendered_sections(document: dict) -> str:
    return cockpit.sections(payload(preview(json.dumps(document).encode(), TODAY)))


def test_every_exposure_reconciles_to_its_total_and_the_shares_are_exact():
    result = payload(preview(json.dumps(RICH).encode(), TODAY))
    assert sum(e["value_minor"] for e in result["exposures"]) == result["total_minor"] == 9920
    assert {e["instrument_id"]: e["actual_bps"] for e in result["exposures"]} == {"fund-a": 6048, "fund-b": 3024, "fund-c": 927}
    shares = sum(e["actual_bps"] for e in result["exposures"])
    assert shares == 9999  # each share rounds half up to whole basis points, so the shares can total one point short
    assert sum(e["difference_bps"] for e in result["exposures"]) == 10_000 - shares


def test_performance_is_time_weighted_and_its_drawdown_is_the_observed_one():
    result = payload(preview(json.dumps(RICH).encode(), TODAY))
    assert result["performance"]["return_bps"] == 556  # 9500 / 9000 over the chain of valued periods, not the cash added
    assert result["performance"]["deposited_minor"] == 420 and result["performance"]["value_change_excluding_flows_minor"] == 500
    assert result["observed_drawdown"] == {"drop_bps": 404, "peak": "2026-12-06", "trough": "2026-12-12"}
    text = cockpit.sections(result)
    assert "5.56%" in text and "4.04% from 2026-12-06 to 2026-12-12" in text


def test_every_deterministic_section_is_shown_with_its_dates_and_assumptions():
    text = rendered_sections(RICH)
    for title in (
        "As-of times",
        "Performance",
        "Benchmark",
        "Concentration",
        "Exposure against your target",
        "Currency",
        "Fund overlap",
        "Where the change came from",
    ):
        assert f"<h3>{title}</h3>" in text, title
    assert "Holdings valued on" in text and "2026-12-12" in text and "not a live price" in text
    assert "Performance measured" in text and "Exchange rates as of" in text
    assert "5.00%" in text and "0.56%" in text  # benchmark 5.00%, portfolio minus benchmark 0.56%
    fees = rendered_sections(FEE)
    assert "<h3>Fee scenario</h3>" in fees and "No deposits, taxes or exchange rates are included. This is a calculation, not a forecast." in fees
    assert "<h3>Fee scenario</h3>" not in text  # the FEE scenario needs one currency, so the multi-currency snapshot shows none
    assert "Only the holdings you disclosed are counted." in text
    assert "not market news, forecasts or advice" in cockpit.FACTS_NOTE


def test_target_gaps_are_shown_and_nothing_is_rebalanced():
    text = rendered_sections(RICH)
    assert "<td>fund-c</td><td>EUR</td><td>9.27%</td><td>10.00%</td><td>0.73%</td>" in text
    assert "Differences are shown only; nothing is rebalanced." in text


def test_a_minimal_snapshot_shows_only_its_dates_and_the_facts_note():
    text = cockpit.sections(
        payload(preview(json.dumps({"version": 1, "priced_on": "2026-12-12", "positions": [position(1, "a", "fund-a", "EUR", 5)]}).encode(), TODAY))
    )
    assert "As-of times" in text and "<h3>Performance</h3>" not in text and "<h3>Fee scenario</h3>" not in text


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"status": "not_connected"}, "No brokerage is connected"),
        ({"status": "not_permitted"}, "need your Finance permission"),
        ({"status": "unavailable"}, "not available right now"),
        (None, "not available right now"),
    ],
)
def test_connected_holdings_say_plainly_when_they_are_not_shown(reply, expected):
    assert expected in cockpit.connected(reply)


def test_connected_holdings_show_capture_and_quote_times_and_flag_stale_values():
    reply = {
        "status": "reported",
        "captured_at": "2026-12-10T09:00:00+00:00",
        "coverage": "complete",
        "stale": True,
        "instruments": [
            {
                "instrument": "fund-a",
                "currency": "EUR",
                "value_minor": 6000,
                "share_bps": 6000,
                "lots": 1,
                "unit_price_minor": 1234,
                "price_observed_at": "2026-12-10T08:59:00+00:00",
            },
            {"instrument": "fund-b", "currency": "EUR", "value_minor": 4000, "share_bps": 4000, "lots": 2, "unit_price_minor": None, "price_observed_at": None},
        ],
        "totals_by_currency": {"EUR": 10000},
    }
    text = cockpit.connected(reply)
    assert "Captured at 2026-12-10T09:00:00+00:00 with complete coverage." in text
    assert cockpit.STALE_AFTER_NOTE in text and "Atlas shows no live price" in text
    assert "<td>fund-a</td><td>EUR</td><td>6000</td><td>60.00%</td><td>1</td><td>1234</td><td>2026-12-10T08:59:00+00:00</td>" in text
    assert "<td>fund-b</td><td>EUR</td><td>4000</td><td>40.00%</td><td>2</td><td>no quote</td><td>not observed</td>" in text
    assert "<td>EUR</td><td>10000</td>" in text


def test_partial_connected_coverage_hides_shares_and_totals_are_not_shown():
    reply = {
        "status": "reported",
        "captured_at": "2026-12-12T09:00:00+00:00",
        "coverage": "partial",
        "stale": False,
        "instruments": [
            {"instrument": "fund-a", "currency": "EUR", "value_minor": 6000, "share_bps": None, "lots": 1, "unit_price_minor": None, "price_observed_at": None}
        ],
        "totals_by_currency": {},
    }
    text = cockpit.connected(reply)
    assert "Coverage is partial, so shares and totals are hidden." in text and cockpit.STALE_AFTER_NOTE not in text
    assert "not available" in text


@pytest.mark.parametrize("builder", ["sections", "connected"])
def test_the_cockpit_has_no_form_button_or_link_so_it_cannot_trade_or_move_money(builder):
    text = rendered_sections(RICH) + rendered_sections(FEE) if builder == "sections" else cockpit.connected({"status": "not_connected"})
    assert not re.search(r"<(form|button|input|a |select|textarea)\b", text)


@pytest.fixture
def site(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 12, 11, tzinfo=UTC)
    store = RecordStore(tmp_path / "finance.sqlite", KEY + "cockpit", frozenset({"finance"}))
    world.sources["finance"] = StoredRecords(store, "finance")
    core = world.build()
    core.start()
    try:
        world.enable(core, "finance")
        yield world, core, atlas_core_link.CoreLink(world.client())
    finally:
        world.close()
        store.close()


def post_form(link, path: str, form: dict[str, str]) -> str:
    status, body = atlas_finance_web.handle(path, form, link.post, link.fetch, today=TODAY, panels=link.fetch)
    assert status == 200
    return body.decode()


def test_the_finance_screen_shows_the_cockpit_before_and_after_saving_through_the_core(site):
    _, _, link = site
    page = post_form(link, "/finance/portfolio/preview", {"snapshot": json.dumps(RICH)})
    assert "Preview: not saved yet" in page and "<h3>Performance</h3>" in page and "<h3>Fund overlap</h3>" in page
    reviewed = {name: html.unescape(value) for name, value in re.findall(r"<input type='hidden' name='(document|digest|revision)' value='([^']*)'>", page)}
    assert "Snapshot saved." in post_form(link, "/finance/portfolio/save", reviewed)
    reloaded = atlas_finance_web.finance_screen(link.fetch, can_write=True, panels=link.fetch).decode()
    assert "Saved snapshot" in reloaded and "<h3>Fund overlap</h3>" in reloaded and "<h3>Benchmark</h3>" in reloaded
    assert "<h3>Connected holdings</h3>" in reloaded
    assert "No brokerage is connected" in reloaded or "need your Finance permission" in reloaded
