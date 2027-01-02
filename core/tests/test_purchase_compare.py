"""UC-023: purchase comparison on total cost, quality, warranty, repairability and resale; return and warranty windows.
SYNTHETIC products only."""

from __future__ import annotations

import pytest

from atlas_core.errors import CoreError
from atlas_core.purchase_compare import Option, compare, due, total_cost, windows

WASHER_A = Option(
    "Washer A",
    "GBP",
    price_minor=49_900,
    running_minor_per_year=6_000,
    resale_minor=5_000,
    warranty_months=24,
    repairability=7,
    quality=8,
    sources={"repairability": "synthetic repair score"},
)
WASHER_B = Option("Washer B", "GBP", price_minor=39_900, running_minor_per_year=9_500, resale_minor=0, warranty_months=12, repairability=4, quality=7)
WASHER_C = Option("Washer C", "GBP", price_minor=59_900, running_minor_per_year=4_000, resale_minor=None, warranty_months=60, repairability=None, quality=8)


def test_total_cost_is_price_plus_running_less_resale_in_exact_minor_units():
    assert total_cost(WASHER_A, 5) == 49_900 + 5 * 6_000 - 5_000
    assert total_cost(WASHER_B, 5) == 39_900 + 5 * 9_500
    assert total_cost(WASHER_C, 5) is None  # resale unknown: no total is guessed


def test_the_cheaper_to_buy_option_can_cost_more_to_own():
    result = compare([WASHER_B, WASHER_A], years=5)
    assert [o["name"] for o in result["options"]] == ["Washer A", "Washer B"]
    assert result["options"][0]["total_minor"] == 74_900 and result["options"][1]["total_minor"] == 87_400
    assert result["best"]["lowest_total"] == "Washer A"
    one_year = compare([WASHER_B, WASHER_A], years=1)
    assert one_year["best"]["lowest_total"] == "Washer B"  # over one year the cheaper price wins


def test_an_option_with_an_unknown_cost_is_listed_unranked_and_says_what_is_unknown():
    result = compare([WASHER_C, WASHER_A, WASHER_B], years=5)
    last = result["options"][-1]
    assert last["name"] == "Washer C" and last["rank"] is None and last["total_minor"] is None
    assert last["unknown"] == ["resale_minor", "repairability"]
    assert [o["rank"] for o in result["options"]] == [1, 2, None]


def test_warranty_repairability_and_quality_are_compared_separately_and_ties_name_every_option():
    best = compare([WASHER_A, WASHER_B, WASHER_C], years=5)["best"]
    assert best["longest_warranty"] == ["Washer C"]
    assert best["most_repairable"] == ["Washer A"]  # C's score is unknown and is not counted
    assert best["highest_quality"] == ["Washer A", "Washer C"]


def test_sources_of_each_figure_are_carried_through():
    row = compare([WASHER_A, WASHER_B], years=3)["options"][0]
    assert row["sources"] == {"repairability": "synthetic repair score"}


@pytest.mark.parametrize(
    ("options", "years"),
    [
        ([WASHER_A], 5),
        ([WASHER_A, WASHER_B], 0),
        ([WASHER_A, WASHER_B], True),
        ([WASHER_A, Option("Washer B", "EUR", price_minor=1)], 5),
        ([WASHER_A, Option("Washer A", "GBP", price_minor=1)], 5),
        ([WASHER_A, Option("Washer X", "GBP", price_minor=-1)], 5),
        ([WASHER_A, Option("Washer X", "GBP", repairability=11)], 5),
        ([WASHER_A, Option("Washer X", "GBP", price_minor=1.5)], 5),  # type: ignore[arg-type]
        ([WASHER_A, Option(" ", "GBP")], 5),
    ],
)
def test_bad_comparisons_are_refused(options, years):
    with pytest.raises(CoreError) as caught:
        compare(options, years)
    assert caught.value.code == "invalid_request"


def test_return_and_warranty_windows_are_exact_dates():
    w = windows("2026-03-10", return_days=30, warranty_months=24)
    assert w == {"bought_on": "2026-03-10", "return_by": "2026-04-09", "warranty_until": "2028-03-10", "warranty_clamped": False}


def test_a_warranty_ending_on_a_missing_day_is_clamped_and_says_so():
    w = windows("2026-01-31", return_days=None, warranty_months=1)
    assert w["warranty_until"] == "2026-02-28" and w["warranty_clamped"] is True and w["return_by"] is None


@pytest.mark.parametrize(("bought", "days", "months"), [("2026-02-30", 30, 12), ("not a date", 1, 1), ("2026-01-01", -1, 12), ("2026-01-01", 30, 9999)])
def test_bad_windows_are_refused(bought, days, months):
    with pytest.raises(CoreError):
        windows(bought, return_days=days, warranty_months=months)


def test_windows_ending_soon_are_listed_soonest_first_and_ended_ones_are_not():
    items = [
        {"name": "Washer A", **windows("2026-12-01", return_days=30, warranty_months=24)},
        {"name": "Kettle", "return_by": "2026-12-20", "warranty_until": "2026-12-25"},
        {"name": "Lamp", "return_by": None, "warranty_until": "2027-06-01"},
    ]
    found = due(items, "2026-12-21", within_days=14)
    assert found == [
        {"name": "Kettle", "what": "Warranty ends", "on": "2026-12-25", "days_left": 4},
        {"name": "Washer A", "what": "Return by", "on": "2026-12-31", "days_left": 10},
    ]
