"""INS-02: what Atlas notices on its own, from synthetic records: money leaks and the dots between bills and trips."""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from atlas_core import insights
from atlas_core.entries import Entry
from atlas_core.finance_calc import Tx
from atlas_core.findings import link_findings, money_findings

TODAY = date(2027, 1, 20)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import atlas_page_web  # noqa: E402


def tx(day, amount, merchant, n=0):
    return Tx(f"{day}-{merchant}-{n}", day, Decimal(amount), "expense", "other", merchant, "EUR")


def test_subscriptions_price_rises_double_charges_and_large_payments():
    records = [tx(day, amount, "StreamCo") for day, amount in (("2026-11-05", "12.99"), ("2026-12-05", "12.99"), ("2027-01-05", "15.99"))]
    records.append(tx("2027-01-05", "9.99", "Old Gym"))  # one month only: not a subscription
    records += [tx(day, "30.00", "Phone AG") for day in ("2026-11-03", "2026-12-03", "2027-01-03")] + [
        tx("2027-01-18", "4.50", "Cafe"),
        tx("2027-01-18", "4.50", "Cafe", 1),
    ]
    records += [tx(f"2026-11-{d:02d}", "5.00", "Bakery") for d in range(1, 11)] + [tx("2027-01-10", "900.00", "Furniture Haus")]
    records = [r for r in records if r.merchant != "StreamCo"] + [
        tx("2026-11-05", "12.99", "StreamCo"),
        tx("2026-12-05", "12.99", "StreamCo"),
        tx("2027-01-05", "15.99", "StreamCo"),
    ]
    cards = {card["title"]: card for card in money_findings(records, TODAY)}
    assert cards["Price went up"]["value"] == "EUR 15.99" and "EUR 36.00 more a year" in cards["Price went up"]["detail"]
    assert cards["Charged twice?"]["detail"].startswith("Cafe charged this 2 times on 2027-01-18")
    assert cards["2 monthly payments"]["value"] == "EUR 45.99 a month" and cards["2 monthly payments"]["detail"].startswith("EUR 551.88 a year if unchanged")
    assert cards["Unusually large"]["value"] == "EUR 900.00"
    assert money_findings([], TODAY) == [] and money_findings(records, date(2027, 6, 1)) == []


def entry(kind, due, amount, party):
    return Entry(kind, party, due, Decimal(amount), "EUR", party, "", ())


def test_what_is_due_the_week_a_trip_starts_is_connected():
    ledger = {"today": TODAY, "entries": [entry("bill", "2027-01-27", "80", "Power Co"), entry("bill", "2027-02-10", "20", "Water")]}
    away, month = link_findings(ledger, [{"destination": "Lisbon", "days_until": 5}])
    assert away["title"] == "Due as you leave for Lisbon" and "Power Co is due 2027-01-27" in away["detail"] and away["kind"] == "travel"
    assert month["value"] == "2" and "EUR 100" in month["detail"]
    assert link_findings(None, []) == [] and link_findings({"today": TODAY, "entries": []}, []) == []
    cards = insights.compute_cards(
        ledger=ledger,
        trips=[{"destination": "Lisbon", "days_until": 5, "title": "x", "temperature_c": 20.0, "condition": "clear", "trip": "1"}],
        findings=money_findings([], TODAY),
    )
    assert any(card["title"] == "Due as you leave for Lisbon" for card in cards) and len(cards) <= insights.MAX_CARDS


def test_nothing_is_claimed_that_the_records_do_not_prove():
    shop = [tx(day, "30.00", "Market") for day in ("2026-11-02", "2026-11-20", "2026-12-03", "2027-01-03")]  # not once a month
    usage = [tx(day, amount, "Power") for day, amount in (("2026-11-01", "40"), ("2026-12-01", "44"), ("2027-01-01", "47"))]  # never held
    titles = [card["title"] for card in money_findings(shop + usage, TODAY)]
    assert "Price went up" not in titles and "1 monthly payment" in titles
    card = money_findings(usage, TODAY)[0]
    reply = "1|You are losing money|Cancel this payment now"
    assert insights.apply_wording([card], reply, [card]) == [card]
    assert insights.today_pick([card], "1|You are losing money", [card]) == [card]


def test_this_day_in_an_earlier_year_brings_back_the_trip_and_the_camera_s_own_photos():
    def photo(taken, source="exif", place="Lisbon"):
        return SimpleNamespace(taken=taken, source=source, place=place)

    assert atlas_page_web._on_this_day([photo("2027-01-20"), photo("2026-01-19"), photo("2025-01-20", source="file")], TODAY) == ""
    kept, atlas_page_web._shot = atlas_page_web._shot, lambda p: "<img>"
    try:
        shown = atlas_page_web._on_this_day([photo("2025-01-20")], TODAY)
    finally:
        atlas_page_web._shot = kept
    assert "On this day, 2 years ago" in shown and "You were near Lisbon." in shown and "<img>" in shown
    trip = {"place": "Porto", "start": date(2026, 1, 18), "end": date(2026, 1, 22)}
    told = atlas_page_web._on_this_day([], TODAY, [trip])
    assert "1 year ago" in told and "trip to Porto" in told
    assert atlas_page_web._on_this_day([], date(2027, 2, 20), [trip]) == ""


def test_only_a_visited_trip_record_is_a_past_trip():
    def row(status):
        return {"id": status, "title": status, "fields": {"destination": "Porto", "starts": "2026-01-18", "ends": "2026-01-22", "journey_status": status}}

    listing = {"records": [row(status) for status in ("visited", "planned", "not_taken")]}
    assert [trip["id"] for trip in atlas_page_web.past_trips(lambda path: listing, TODAY)] == ["visited"]


def test_a_page_shows_what_was_noticed_and_not_the_totals_it_already_shows():
    card = {"kind": "money", "title": "Price went up", "value": "EUR 15.99", "detail": "StreamCo was EUR 12.99"}
    shown = atlas_page_web._noticed({"insights": [card, card | {"title": "Spending in 2026-12"}]})
    assert "Price went up" in shown and "Spending in" not in shown and atlas_page_web._noticed({}) == ""
