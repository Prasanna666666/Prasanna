"""PAGE-01 extra visuals: spending by category, month-end balance, 30-day health trend, and the `missing` list.

Synthetic data only. Every visual is absent unless its input is there; a visual the Core cannot compute is named in `missing` with the input it needs.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from atlas_core import pages
from atlas_core.finance_calc import Tx, category_view, month_end_projection
from atlas_core.health_history import thirty_day_trend
from atlas_core.records import Record

HEALTH = "health"


def _tx(record_id: str, day: str, amount: str, category: str, kind: str = "expense") -> Tx:
    return Tx(record_id, day, Decimal(amount), kind, category, "Shop", "EUR")


def _titles(body: dict) -> list[str]:
    return [visual["title"] for visual in body["visuals"]]


def _money_summary(**extra) -> dict:
    summary = {
        "state": "ready",
        "currency": "EUR",
        "transaction_count": 3,
        "months": [{"month": "2026-11", "total": "100.00"}, {"month": "2026-12", "total": "60.00"}],
    }
    summary.update(extra)
    return summary


def _categories() -> dict:
    return {"rows": [{"category": "Food", "total": "40.00"}, {"category": "Rent", "total": "20.00"}], "more": False, "total": "60.00"}


def _projection() -> dict:
    return {
        "currency": "EUR",
        "as_of": "2026-12-15",
        "balance": "1000.00",
        "bills_due": "150.00",
        "bill_count": 2,
        "month_end": "2026-12-31",
        "projected": "850.00",
    }


def _body(page: str, inputs: dict) -> dict:
    return pages.build(page, inputs, [])


def test_category_view_counts_only_categorised_expenses_of_the_month():
    txs = [
        _tx("a", "2026-12-02", "40.00", "Food"),
        _tx("b", "2026-12-03", "20.00", "Rent"),
        _tx("c", "2026-12-04", "5.00", "uncategorised"),
        _tx("d", "2026-11-04", "99.00", "Food"),
        _tx("e", "2026-12-05", "9.00", "Food", kind="income"),
    ]
    view = category_view(txs, "2026-12")
    assert [(row["category"], row["total"]) for row in view["rows"]] == [("Food", "40.00"), ("Rent", "20.00")]
    assert view["total"] == "60.00"
    assert view["more"] is False


def test_category_donut_appears_only_with_categorised_transactions():
    with_categories = _body("money", {"money": _money_summary(categories=_categories())})
    donut = [v for v in with_categories["visuals"] if v["title"] == pages.TITLE_CATEGORY]
    assert len(donut) == 1 and donut[0]["kind"] == "ring"
    assert donut[0]["value"] == "EUR 60.00"
    assert [item["label"] for item in donut[0]["items"]] == ["Food", "Rent"]
    assert pages.TITLE_CATEGORY not in [v["title"] for v in _body("money", {"money": _money_summary()})["visuals"]]
    assert category_view([_tx("c", "2026-12-04", "5.00", "uncategorised")], "2026-12") == {}


def test_month_end_projection_needs_a_balance_and_planned_bills():
    statements = [{"currency": "EUR", "period_end": "2026-12-15", "closing": "1000.00"}]
    bills = [
        {"currency": "EUR", "due_date": "2026-12-20", "amount": "100.00"},
        {"currency": "EUR", "due_date": "2026-12-28", "amount": "50.00", "matching_expense_id": "exp-1"},
        {"currency": "EUR", "due_date": "2027-01-02", "amount": "70.00"},
    ]
    today = date(2026, 12, 16)
    projection = month_end_projection(statements, bills, today, "EUR")
    assert projection["bills_due"] == "100.00" and projection["bill_count"] == 1
    assert projection["projected"] == "900.00" and projection["month_end"] == "2026-12-31"
    assert month_end_projection([], bills, today, "EUR") == {}  # no stated balance
    assert month_end_projection(statements, [], today, "EUR") == {}  # no planned bills
    assert month_end_projection(statements, bills[1:2], today, "EUR") == {}  # the only bill is already matched to a payment


def test_projection_visual_appears_only_with_balance_and_bills():
    shown = _body("money", {"money": _money_summary(month_end=_projection())})
    visual = [v for v in shown["visuals"] if v["title"] == pages.TITLE_PROJECTION]
    assert len(visual) == 1 and visual[0]["value"] == "EUR 850.00"
    hidden = _body("money", {"money": _money_summary()})
    assert pages.TITLE_PROJECTION not in _titles(hidden)


def _readings(count: int, *, measure: str = "weight", unit: str = "kg", start: date = date(2026, 12, 1)) -> list[Record]:
    out = []
    for index in range(count):
        day = date.fromordinal(start.toordinal() + index)
        out.append(
            Record(
                f"r{index:03d}",
                HEALTH,
                f"{day.isoformat()}T08:00:00+00:00",
                "reading",
                {"measure": measure, "unit": unit, "value": f"{80 + index % 3}.5", "basis": "measured"},
            )
        )
    return out


def test_health_trend_needs_at_least_seven_readings():
    today = date(2026, 12, 27)
    assert thirty_day_trend(_readings(6), today) == {}
    trend = thirty_day_trend(_readings(7), today)
    assert trend["measure"] == "weight" and trend["readings"] == 7
    assert len(trend["blocks"]) == 5 and sum(block["count"] for block in trend["blocks"]) == 7
    body = _body("health", {"wellbeing": {"state": "ready", "reading_count": 7, "measures": [], "trend": trend}})
    track = [v for v in body["visuals"] if v["title"].startswith(pages.TITLE_TREND)]
    assert len(track) == 1 and track[0]["kind"] == "track"
    assert not any(item["visual"] == "health_trend_30_days" for item in body["missing"])


def test_health_trend_ignores_readings_outside_thirty_days():
    old = _readings(10, start=date(2026, 9, 1))
    assert thirty_day_trend(old, date(2026, 12, 27)) == {}


def test_no_data_means_the_visual_is_absent_and_named_in_missing():
    body = _body("money", {"money": _money_summary()})
    missing = {item["visual"]: item["needs"] for item in body["missing"]}
    assert set(missing) == {"spending_by_category", "month_end_projection"}
    assert "Categorised transactions" in missing["spending_by_category"]
    assert "planned bill" in missing["month_end_projection"]
    assert not any(v["title"] in (pages.TITLE_CATEGORY, pages.TITLE_PROJECTION) for v in body["visuals"])

    health = _body("health", {"wellbeing": {"state": "ready", "reading_count": 3, "measures": []}})
    assert [item["visual"] for item in health["missing"]] == ["health_trend_30_days"]

    photos = _body("photos", {"photos": {"state": "metadata_snapshot", "months": [{"month": "2026-11", "photos": 2, "videos": 0}], "total_in_snapshot": 2}})
    assert [item["visual"] for item in photos["missing"]] == ["places_and_events"]
    assert all(v["title"] != pages.TITLE_PLACES for v in photos["visuals"])


def test_no_source_has_an_empty_missing_list():
    body = _body("money", {})
    assert body == {"status": "no_source", "page": "money", "summary": {}, "visuals": [], "insights": [], "missing": []}


def test_present_visuals_leave_nothing_missing_for_money():
    body = _body("money", {"money": _money_summary(categories=_categories(), month_end=_projection())})
    assert body["missing"] == []
