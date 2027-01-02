"""INS-02: what Atlas notices on its own, from synthetic records: money leaks and the dots between bills and trips."""

import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from atlas_core import insights
from atlas_core.entries import Entry
from atlas_core.finance_calc import Tx
from atlas_core.findings import energy_findings, health_findings, link_findings, memories, money_findings, photo_findings, trip_findings
from atlas_core.records import Record
from atlas_core.understanding import checked_facts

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
    assert money_findings([], TODAY) == []
    ended = [card["title"] for card in money_findings(records, date(2027, 6, 1))]  # nothing is still charging by June
    assert not {"Price went up", "Charged twice?", "2 monthly payments", "Unusually large"} & set(ended)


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
    kept, atlas_page_web._shot = atlas_page_web._shot, lambda p, **_: "<img>"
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


def test_a_finance_page_that_cannot_count_says_so():
    failed = SimpleNamespace(fetch=lambda path: {"state": "failed", "code": "bad_period"})
    assert "could not be counted" in atlas_page_web._uncounted(failed)
    assert atlas_page_web._uncounted(SimpleNamespace(fetch=lambda path: {"state": "ready"})) == ""


def steps(day, value, n=0):
    return Record(f"s{day}{n}", "health", day.isoformat(), "Steps", {"measure": "steps", "value": str(value), "unit": "steps", "basis": "measured"})


def test_health_readings_are_compared_by_code_and_a_doubtful_day_is_not_counted():
    rows = [steps(TODAY - timedelta(days=n), 9000 if n < 30 else 6000) for n in range(60)]
    cards = {card["title"]: card for card in health_findings(rows, TODAY)}
    assert cards["Steps, last 30 days"]["value"] == "9,000 steps" and cards["Steps, last 30 days"]["detail"].startswith("Up from 6,000 steps")
    assert health_findings([*rows, steps(TODAY, 100, 1)], TODAY) == []  # two readings on one day: which counts is not known


def test_a_trip_is_set_beside_the_money_and_readings_of_its_days():
    trip = {"destination": "Porto", "starts": "2026-12-01T09:00:00Z", "ends": "2026-12-03T18:00:00Z", "journey_status": "visited"}
    rows = [steps(date(2026, 12, n), 14000) for n in (1, 2, 3)] + [steps(date(2026, 11, n), 7000) for n in range(1, 31)]
    cards = {card["title"]: card for card in trip_findings([trip], TODAY, [tx("2026-12-02", "80.00", "Tasca")], rows)}
    assert cards["What Porto cost"]["value"] == "EUR 80.00" and cards["Steps in Porto"]["value"] == "14,000 steps"
    assert trip_findings([trip | {"journey_status": "planned"}], TODAY, [], rows) == []


def test_photo_facts_need_the_whole_library():
    timeline = {
        "state": "metadata_snapshot",
        "months": [{"month": "2026-11", "photos": 40}, {"month": "2026-12", "photos": 5}],
        "places": [{"label": "Dublin", "photos": 30}],
    }
    assert [card["title"] for card in photo_findings(timeline)] == ["Your busiest month", "Most photographed: Dublin"]
    assert photo_findings(timeline | {"input_capped": True}) == []


def test_a_memory_is_whatever_the_model_found_on_the_day_the_item_names():
    text = "We got the keys on 22 January 2024."
    reply = '{"facts": [{"kind": "moment", "about": "Got the keys", "due": "2024-01-22"}]}'
    (fact,) = checked_facts(reply, text) or []
    assert (fact.kind, fact.due) == ("moment", "2024-01-22")
    assert checked_facts(reply, "We got the keys.") == []  # no day in the text: no memory
    kept = Entry("moment", "Got the keys", "2024-01-22", None, None, "", "", ())
    (card,) = memories({"today": TODAY, "entries": [kept]})
    assert (card["title"], card["value"]) == ("Got the keys", "3 years ago this week")
    assert memories({"today": date(2027, 6, 1), "entries": [kept]}) == []
    december = Entry("moment", "Moved in", "2023-12-31", None, None, "", "", ())
    assert memories({"today": date(2027, 1, 2), "entries": [december]})[0]["value"] == "3 years ago this week"  # across New Year


def test_the_model_chooses_findings_by_number_and_writes_no_word_of_them():
    cards = money_findings([tx(day, "9.00", "Bakery", n) for n, day in enumerate(f"2026-12-{d:02d}" for d in range(1, 13))], TODAY)
    extra = [{**cards[0], "title": name} for name in "abcdefg"]
    assert [card["title"] for card in insights.picked(extra, "3, 1 and 9. You spend too much!")] == ["c", "a", "b"]
    assert insights.picked(extra, "no idea") == extra[:3]


def _drawn(title, value, detail, kind="money", **given):
    card = {"kind": kind, "title": title, "value": value, "detail": detail}
    return atlas_page_web._poster(card, atlas_page_web._context(**given), "lead")


def test_a_story_s_picture_stands_only_for_what_its_card_says():
    rise = _drawn("Price went up", "EUR 15.99", "StreamCo was EUR 12.99. If it stays, EUR 36.00 more a year")
    assert "a-duel" in rise and "--h:0.812" in rise and "€12.99</b>" in rise and "36.00</b>" not in rise
    assert _drawn("Charged twice?", "EUR 4.50", "Corner Cafe charged this 2 times on 2026-12-18").count("<b>€4.50</b>") == 2
    share = _drawn("Most of it is food", "29%", "of the year")
    assert share.count("class=on") == 29 and share.count("<i") == 100
    week = _drawn("Steps on Fridays", "9,692 steps", "Your average Friday. Lowest: Saturday, 8,430 steps", "wellbeing")
    assert week.count("class='on'") == 1 and "--h:0.870" in week
    assert _drawn("You signed the lease", "3 years ago", "4 January 2024", "papers").count("<circle r=") == 3
    other = _drawn("A <new> sort of card", "Something", "With nothing to draw", "unheard")
    assert "a-sign" in other and "A &lt;new&gt; sort" in other and "<new>" not in other


def test_two_figures_in_different_units_are_never_drawn_side_by_side():
    assert "a-duel" not in _drawn("Mixed", "EUR 15.99", "It was USD 12.99")
    assert "a-duel" not in _drawn("Mixed", "7.4 hours", "Up from 62 bpm", "wellbeing")


def test_a_story_about_one_day_marks_that_day_on_its_chart():
    points = [("2026-12-01", 5.0, "5"), ("2026-12-02", 9.0, "9"), ("2026-12-03", 4.0, "4")]
    assert "left:50.0%" in atlas_page_web._line(points, tips=False, mark=1) and "left:100.0%" in atlas_page_web._line(points, tips=False)


def test_energy_facts_come_only_from_a_meter_with_no_gap():
    days = [{"day": (TODAY - timedelta(days=n)).isoformat(), "energy_wh": 5000 if n < 7 else 8000} for n in range(14)]
    report = {"summary": {"measured_days": days, "missing_seconds": 0}}
    first = energy_findings(report)[0]
    assert (first["title"], first["value"]) == ("Energy, last 7 days", "35.0 kWh") and first["detail"].startswith("Down from 56.0 kWh")
    assert energy_findings({"summary": {"measured_days": days, "missing_seconds": 60}}) == [] and energy_findings(None) == []


def test_a_page_opens_with_the_top_three_of_the_day_ranked_again_each_day():
    from types import SimpleNamespace

    from atlas_core.service import TaskService

    asked, day = [], [date(2027, 1, 19)]
    core = SimpleNamespace(today_date=lambda: day[0], _insight_plan=lambda instruction, *_: asked.append(instruction) or "4, 2, 1")
    found = [{"kind": "money", "title": t, "value": "1", "detail": "d", "source": "finance"} for t in "abcdefg"]
    assert [card["title"] for card in TaskService.choose(core, found, ["finance"])] == ["d", "b", "a"]
    day[0] = date(2027, 1, 20)
    TaskService.choose(core, found, ["finance"])
    assert asked[0] != asked[1] and "2027-01-20" in asked[1]  # a new day is a new question, so yesterday's ranking is not kept
    shown = atlas_page_web._noticed({"insights": found})
    assert shown.count("class='poster") == 3 and "Top 3 today" in shown and shown.index(">a<") < shown.index(">b<") < shown.index(">c<")
