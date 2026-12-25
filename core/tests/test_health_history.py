"""UC-018 / SCR-03: every reading of a measure from the signed Core route to the Health page's chart, its evidence and the reviewed dossier.

The page tests run through the real Handler on a real socket, the real CoreLink and a real Core with an encrypted record store. Synthetic data only."""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_health_dossier_web as dossier_web
import atlas_health_history_web as history_web
import atlas_web
from conftest import KEY
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core import health_history
from atlas_core.api import Request
from atlas_core.errors import CoreError
from atlas_core.health_history import PAGE_READINGS, history_page
from atlas_core.identity import sign_request
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoredRecords

PATH = "/v1/health/history"
WEIGHT = {"measure": "Body weight", "unit": "kg"}
NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)


def reading(ident, when, value, *, measure="Body weight", unit="kg", basis="measured", source="Owner CSV"):
    return Record(ident, "health", when, measure, {"measure": measure, "unit": unit, "value": value, "basis": basis, "source": source})


# Six readings: one spacing is a long gap, one value is a typing mistake, one has more decimals than a scale shows.
WEIGHTS = [
    reading("w1", "2026-06-01T07:00:00+00:00", "72.4"),
    reading("w2", "2026-06-04T07:00:00+00:00", "72.1"),
    reading("w3", "2026-08-15T07:00:00+00:00", "71.8"),
    reading("w4", "2026-08-18T07:00:00+00:00", "715", source="Owner entry"),
    reading("w5", "2026-08-21T07:00:00+00:00", "71.625", basis="estimated"),
    reading("w6", "2026-08-24T07:00:00+00:00", "71.2"),
]
PULSE = [reading("p1", "2026-10-12T08:00:00+00:00", "61", measure="Resting heart rate", unit="bpm", source="Owner entry")]


def page(records, **extra):
    return history_page(records, {**WEIGHT, **extra}, "grant-1")


def by_id(result):
    return {row["record_id"]: row for row in result["readings"]}


# ---- the Core's own rules -----------------------------------------------------------------------------------------------------------------------------


def test_every_reading_comes_back_exact_with_its_date_unit_and_record_and_a_sensible_display_value():
    result = page(WEIGHTS)
    assert [row["record_id"] for row in result["readings"]] == ["w6", "w5", "w4", "w3", "w2", "w1"]
    row = by_id(result)["w5"]
    assert (row["value"], row["display"], row["display_is_rounded"]) == ("71.625", "71.6", True)
    assert (row["observed_at"], row["basis"], row["source"], result["unit"]) == ("2026-08-21T07:00:00+00:00", "estimated", "owner_csv", "kg")
    assert by_id(result)["w6"]["display_is_rounded"] is False


def test_an_impossible_value_is_marked_but_not_changed_and_a_possible_outlier_is_marked_differently():
    rows = by_id(page(WEIGHTS))
    assert rows["w4"]["quality"] == "outside_possible_range" and rows["w4"]["value"] == "715"
    assert [ident for ident, row in rows.items() if "quality" in row] == ["w4"]
    typo = by_id(page([*WEIGHTS, reading("w7", "2026-08-25T07:00:00+00:00", "7.12")]))
    assert typo["w7"]["quality"] == "unlike_other_readings" and typo["w7"]["value"] == "7.12"


def test_an_ordinary_change_and_an_unknown_measure_are_never_marked():
    assert page(WEIGHTS[:3])["flagged"] == 0
    odd = [reading(f"m{n}", f"2026-06-0{n}", value, measure="Mood", unit="points") for n, value in enumerate(("5", "5", "5", "5", "900"), 1)]
    result = history_page(odd, {"measure": "Mood", "unit": "points"}, "g")
    assert result["flagged"] == 0 and result["quality_check"] == {"state": "not_checked"}


def test_a_gap_is_reported_on_the_reading_after_it():
    result = page(WEIGHTS)
    assert {ident: row.get("gap_before_days") for ident, row in by_id(result).items()} == {"w1": None, "w2": None, "w3": 72, "w4": None, "w5": None, "w6": None}
    assert result["gap_rule_days"] == 9  # three times the owner's usual three days


def test_a_comparison_needs_two_dates_that_agree_and_are_not_marked():
    assert page(WEIGHTS)["trend"]["change"] == "-1.2"
    assert page(WEIGHTS[:1])["trend"] == {"state": "one_reading"}
    assert page([WEIGHTS[0], reading("x", "2026-06-01T09:00:00+00:00", "72.0")])["trend"] == {"state": "insufficient_dates"}
    assert page([*WEIGHTS[:2], reading("x", "2026-06-04T09:00:00+00:00", "70.0")])["trend"] == {"state": "ambiguous"}
    assert page(WEIGHTS[:4])["trend"] == {"state": "unusual_endpoint"}


def test_the_period_is_inclusive_and_a_backwards_one_is_refused():
    chosen = page(WEIGHTS, first="2026-06-04", last="2026-08-15")
    assert set(by_id(chosen)) == {"w2", "w3"} and chosen["total"] == 2
    assert page(WEIGHTS, first="2026-09-01")["state"] == "empty"
    with pytest.raises(CoreError):
        page(WEIGHTS, first="2026-09-01", last="2026-08-01")


def test_paging_covers_every_reading_once_and_a_cursor_dies_with_its_records_or_grant():
    start = date(2020, 1, 1)
    many = [reading(f"r{n}", (start + timedelta(days=n)).isoformat(), f"{70 + n % 5}.1") for n in range(PAGE_READINGS + 20)]
    first = page(many)
    second = page(many, cursor=first["next_cursor"])
    seen = [row["record_id"] for row in first["readings"] + second["readings"]]
    assert len(seen) == len(set(seen)) == len(many) and second["next_cursor"] is None
    assert page([*many, reading("new", "2026-01-01", "71")], cursor=first["next_cursor"]) == {"state": "changed"}
    assert history_page(many, {**WEIGHT, "cursor": first["next_cursor"]}, "grant-2") == {"state": "changed"}


# ---- the signed route and the page --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def health(tmp_path):
    store = RecordStore(tmp_path / "health.sqlite", KEY + "h", frozenset({"health"}))
    source = StoredRecords(store, "health")
    store_all = source.import_owner_health
    assert store_all(WEIGHTS + PULSE, lambda commit: (commit(), True)[1]) == 7
    world = OpsWorld(tmp_path, records={"health": (source, KEY + "hea")})
    world.clock.now = NOW
    core = world.build()
    core.start()
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    try:
        yield world, core, web, source
    finally:
        web.close()
        world.close()
        store.close()


def ask(world, core, body, client="client-mac-0001", key=None, verb="POST"):
    data = json.dumps(body).encode()
    headers = sign_request(key or world.key, client, verb, PATH, data, world.clock(), version="1.1")
    reply = core.api.handle(Request(verb, PATH, headers, data))
    return reply.status, json.loads(reply.body)


def view(measure="Body weight", unit="kg", **more):
    return "/health?" + urlencode({"metric": json.dumps([measure, unit]), **more})


def point_links(body):
    return [html.unescape(link) for link in re.findall(r"<a class='point' tabindex='-1' href='([^']*)'", body.split("class='narrow'")[0])]


def test_the_route_is_for_the_owner_under_the_health_grant_only(health):
    world, core, _web, _source = health
    assert ask(world, core, WEIGHT) == (200, {"state": "denied"})
    world.enable(core, "health")
    status, result = ask(world, core, WEIGHT)
    assert status == 200 and result["total"] == 6
    assert ask(world, core, WEIGHT, client="phone-device-0001", key=world.device_key)[0] == 403
    assert ask(world, core, WEIGHT, verb="GET")[0] == 400
    assert ask(world, core, {**WEIGHT, "first": "2026-13-01"})[0] == 400
    assert ask(world, core, {**WEIGHT, "extra": "x"})[0] == 400
    core.designation.withdraw("health", "withdraw-history")
    assert ask(world, core, WEIGHT) == (200, {"state": "denied"})


def test_a_withdrawal_during_the_read_withholds_every_reading(health, monkeypatch):
    world, core, _web, source = health
    world.enable(core, "health")
    original = type(source).records.fget

    def read_then_withdraw(self):
        rows = original(self)
        core.designation.withdraw("health", "withdraw-during-history")
        return rows

    monkeypatch.setattr(type(source), "records", property(read_then_withdraw))
    status, result = ask(world, core, WEIGHT)
    assert "readings" not in result and (status, result.get("state")) in {(200, "denied"), (403, None)}


def test_the_page_plots_every_reading_and_each_point_opens_its_evidence(health):
    world, core, web, _source = health
    world.enable(core, "health")
    body = web.call("GET", view())
    links = point_links(body)
    assert len(links) == 6
    assert "exactly" not in body and "-1.2 kg since 2026-06-01, when it was 72.4 kg" in body
    assert "72 days without readings" in body and "2026-06-04 to 2026-08-15 (72 days)" in body
    assert "1 reading needs checking" in body and "Not a possible value, off the scale" in body
    assert body.count("class='line'") == 4  # two runs, one on each side of the gap, in the wide and the narrow drawing
    opened = web.call("GET", next(link for link in links if "reading=w5" in link).partition("#")[0])
    evidence = opened.split("id='evidence'")[1].split("</div>")[0]
    for words in (
        "71.6 kg on 2026-08-21",
        "71.625 kg (shown as 71.6)",
        "2026-08-21 07:00 UTC",
        "estimated",
        "a CSV you imported",
        "<dd>w5</dd>",
        "Earlier reading",
        "Later reading",
    ):
        assert words in evidence, words
    marked = web.call("GET", next(link for link in links if "reading=w4" in link).partition("#")[0])
    assert "<dd>715 kg</dd>" in marked and "The reading was not changed." in marked


def test_a_marked_reading_gets_a_next_step_bound_to_its_own_source_and_an_unmarked_one_none():
    marked = {"record_id": "w4", "display": "715", "value": "715", "display_is_rounded": False, "observed_at": "2026-08-18 07:00:00", "basis": "measured"}
    choice = history_web.Choice("Body weight", "kg", reading="w4")
    for source, words in (
        ("apple_health_export", "Check it in your Apple Health export, the file you imported"),
        ("owner_csv", "Check the row for this record in the CSV you imported"),
        ("owner_entry", "Check the value you entered"),
    ):
        evidence = history_web._evidence([{**marked, "source": source, "quality": "outside_possible_range"}], choice)
        assert f"Next step: {words} before you rely on it. Record w4." in evidence, source
    plain = history_web._evidence([{**marked, "source": "owner_entry"}], choice)
    assert "Next step" not in plain


def test_the_owner_chooses_the_measure_and_the_dates(health):
    world, core, web, _source = health
    world.enable(core, "health")
    one = web.call("GET", view("Resting heart rate", "bpm"))
    assert len(point_links(one)) == 1 and "One reading is not a trend." in one and " since " not in one.split("id='history'")[1].split("</section>")[0]
    some = web.call("GET", view(range="custom", first="2026-08-01", last="2026-08-31"))
    assert len(point_links(some)) == 4 and "value='2026-08-01'" in some
    assert "No readings in this period." in web.call("GET", view(range="custom", first="2025-01-01", last="2025-02-01"))
    backwards = web.call("GET", view(range="custom", first="2026-09-01", last="2026-08-01"))
    assert "Those dates cannot be used" in backwards and len(point_links(backwards)) == 6
    assert "Resting heart rate" in web.call("GET", "/health?metric=%5B%22x%22")  # an unusable measure shows the newest one


def test_without_the_grant_the_page_shows_no_reading(health):
    _world, _core, web, _source = health
    body = web.call("GET", view())
    assert "Not allowed by your health grant" in body and "72.4" not in body and "class='point'" not in body


def test_medications_and_appointments_stand_beside_the_readings(health):
    world, core, web, _source = health
    world.enable(core, "health")
    entry = {"id": "med-note-0001", "recorded_at": "2026-08-20T08:00:00+00:00", "name": "Synthetic <b>tablet", "note": "one"}
    assert web.site.core_post("/v1/health/medication-log", entry)["status"] == "saved"
    event = {
        "id": "cal-1",
        "date": "2026-10-28T09:00:00+00:00",
        "title": "Synthetic clinic visit",
        "fields": {"starts": "2026-10-28T09:00:00+00:00", "location": "Room 4"},
    }
    assert world.client().act("calendar.create", event)["status"] == "done"
    body = web.call("GET", view(find="clinic"))
    assert "Synthetic &lt;b&gt;tablet" in body and "class='event med'" in body
    assert "Synthetic clinic visit" in body and "Room 4" in body
    assert "None recorded." in web.call("GET", view(range="custom", first="2026-06-01", last="2026-06-30"))


# ---- the dossier --------------------------------------------------------------------------------------------------------------------------------------


def download(web, form):
    connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=60)
    headers = {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
    connection.request("POST", "/health/dossier/download", urlencode(form), headers)
    reply = connection.getresponse()
    body, kind = reply.read().decode(), reply.getheader("Content-Disposition") or ""
    connection.close()
    return kind, body


def digest(body):
    return re.search(r"name='digest' value='([0-9a-f]{64})'", body).group(1)


def test_the_dossier_is_saved_only_as_the_owner_reviewed_it(health):
    world, core, web, source = health
    world.enable(core, "health")
    entry = {"id": "med-note-0001", "recorded_at": "2026-08-20T08:00:00+00:00", "name": "Synthetic tablet", "note": ""}
    web.site.core_post("/v1/health/medication-log", entry)
    start = web.call("GET", "/health/dossier?" + urlencode({"metric": json.dumps(["Body weight", "kg"]), "range": "all"}))
    assert "715 kg" in start and "Not a possible value" in start and "not a diagnosis or advice" in start
    form = {"metric0": json.dumps(["Body weight", "kg"]), "range": "all", "med_0": "med-note-0001", "leave_0_2": "w4", "questions": "Is <this> normal?"}
    review = web.call("POST", "/health/dossier", form)
    document = review.split("<article class='dossier'")[1].split("</article>")[0]
    assert "715" not in document and "1 left out by me" in document and "Synthetic tablet" in document and "Is &lt;this&gt; normal?" in document
    signed = {**form, "digest": digest(review)}
    kind, body = download(web, signed)
    assert kind == "" and "Tick that you have read the dossier" in body
    signed["reviewed"] = "yes"
    kind, body = download(web, signed)
    assert kind.startswith("attachment;") and "71.625 kg" in body and "Synthetic tablet" in body and "<form" not in body
    assert "Open original" in review and "href='/health?" in review  # the in-app review keeps its link to the original
    assert (
        "Check original availability in Atlas" in body and "Open original" not in body and "href='/health" not in body
    )  # the saved file has no route to follow
    assert (
        "Original kept in Atlas" not in body and "<th>Record</th>" in body and re.search(r"<td>[^<]+</td></tr>", body)
    )  # the record id column stays, no custody claimed
    kind, body = download(web, {**signed, "questions": "Something else"})
    assert kind == "" and "changed since you read the dossier" in body
    source.import_owner_health([reading("w9", "2026-09-01T07:00:00+00:00", "71.0")], lambda commit: (commit(), True)[1])
    kind, body = download(web, signed)
    assert kind == "" and "changed since you read the dossier" in body and "71.0 kg" in body


def test_a_dossier_shows_nothing_after_the_grant_is_withdrawn_and_no_comparison_on_a_left_out_reading(health):
    world, core, web, _source = health
    world.enable(core, "health")
    form = {"metric0": json.dumps(["Body weight", "kg"]), "leave_0_0": "w6"}
    document = web.call("POST", "/health/dossier", form).split("<article class='dossier'")[1].split("</article>")[0]
    assert " since " not in document and "71.2" not in document
    core.designation.withdraw("health", "withdraw-dossier")
    refused = web.call("POST", "/health/dossier", form)
    assert "Health records are not available" in refused and "72.4" not in refused


# ---- the page's own reading of the Core's pages -------------------------------------------------------------------------------------------------------


def test_older_pages_are_one_link_away_and_a_change_between_pages_starts_again():
    start = date(2018, 1, 1)
    many = [reading(f"r{n}", (start + timedelta(days=n)).isoformat(), "70.1") for n in range(3 * PAGE_READINGS)]

    def post(_path, body):
        return history_page(many, body, "g")

    choice = history_web.Choice("Body weight", "kg")
    newest = history_web.read(post, choice)
    assert len(newest["readings"]) == 2 * PAGE_READINGS and newest["readings"][-1]["record_id"] == "r1499"
    body = history_web.section(newest, choice, [], None, None)
    assert "The chart shows 1000 of 1500 readings" in body and "Show earlier readings" in body
    older = history_web.read(post, history_web.Choice("Body weight", "kg", cursor=newest["next_cursor"]))
    assert [older["readings"][0]["record_id"], older["readings"][-1]["record_id"], older["next_cursor"]] == ["r0", "r499", None]
    many.append(reading("late", "2026-01-01", "70.2"))
    again = history_web.read(post, history_web.Choice("Body weight", "kg", cursor=newest["next_cursor"]))
    assert again["restarted"] is True and again["readings"][-1]["record_id"] == "late"


def test_a_denied_or_changing_history_read_shows_no_summary_figures():
    """UC-018: with no current read the summary figures are withheld, not shown as if they were current."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import atlas_health_history_web as hw

    measures = [{"measure": "weight", "unit": "kg", "latest": {"value": "81.4", "date": "2026-12-20"}, "count": 3}]
    choice = hw.Choice(measure="weight", unit="kg")
    for state in ("denied", "changed"):
        html_out = hw.section({"state": state}, choice, measures, None, None)
        assert "81.4" not in html_out and "role='status'" in html_out


# ---- quality marks, comparisons and gaps beyond the page on screen -------------------------------------------------------------------------------------

MARCH = [
    reading("o1", "2025-03-01T07:00:00+00:00", "100"),
    reading("o2", "2025-03-02T07:00:00+00:00", "100"),
    reading("o3", "2025-03-03T07:00:00+00:00", "100"),
]
JUNE = [reading("a", "2026-06-01T07:00:00+00:00", "30"), reading("b", "2026-06-05T07:00:00+00:00", "100"), reading("c", "2026-06-09T07:00:00+00:00", "30")]
JUNE_PERIOD = {"first": "2026-06-01", "last": "2026-06-09"}


def test_an_out_of_period_correction_changes_the_revision_of_a_page_whose_marks_it_moves(monkeypatch):
    """The marks in the period are judged against the middle of every reading of the measure. One correction outside the period moves that middle, so a
    cursor from before the correction must not serve the old marks."""
    monkeypatch.setattr(health_history, "PAGE_READINGS", 2)
    first = page([*JUNE, *MARCH], **JUNE_PERIOD)
    assert [row["record_id"] for row in first["readings"]] == ["c", "b"] and first["flagged"] == 2
    corrected = [reading("o1", "2025-03-01T07:00:00+00:00", "30"), *MARCH[1:]]  # an ordinary correction to one reading, outside the period
    assert page([*JUNE, *corrected], cursor=first["next_cursor"], **JUNE_PERIOD) == {"state": "changed"}
    fresh = page([*JUNE, *corrected], **JUNE_PERIOD)
    assert fresh["flagged"] == 0 and "quality" not in by_id(fresh)["c"]


def test_a_correction_between_two_pages_of_one_read_never_mixes_the_two_versions(monkeypatch):
    monkeypatch.setattr(health_history, "PAGE_READINGS", 2)
    records = [*JUNE, *MARCH]
    calls = []

    def post(_path, body):
        calls.append(body)
        if len(calls) == 2:  # the correction lands after the first page was read
            records[3] = reading("o1", "2025-03-01T07:00:00+00:00", "30")
        return history_page(records, body, "g")

    choice = history_web.Choice("Body weight", "kg", span="custom", first="2026-06-01", last="2026-06-09")
    result = history_web.read(post, choice)
    assert result["flagged"] == 0 and [row["record_id"] for row in result["readings"]] == ["a", "b", "c"]
    assert "quality" not in by_id(result)["c"] and result["next_cursor"] is None


def test_a_long_history_names_the_source_and_the_gaps_of_its_comparison_beyond_the_loaded_pages():
    """The chart loads the newest 1000 readings. The comparison starts 1400 readings back, so its source and the gap in that part of the history must
    still be named, on the chart and in the dossier."""
    start = date(2018, 1, 1)
    days = [start + timedelta(days=n + (60 if n > 200 else 0)) for n in range(1500)]  # one break of 61 days, in the oldest part
    records = [
        reading(f"h{n}", f"{day.isoformat()}T07:00:00+00:00", "80.0" if n == 0 else "70.1", source="Apple Health export" if n == 0 else "Owner CSV")
        for n, day in enumerate(days)
    ]
    records[-1] = reading("h1499", f"{days[-1].isoformat()}T07:00:00+00:00", "71.2")

    def post(_path, body):
        return history_page(records, body, "g")

    choice = history_web.Choice("Body weight", "kg")
    newest = history_web.read(post, choice)
    assert len(newest["readings"]) == 2 * PAGE_READINGS and "h0" not in by_id(newest)
    body = history_web.section(newest, choice, [], None, None)
    assert "when it was 80.0 kg (Apple Health export)" in body and "latest reading is 71.2 kg" in body
    assert f"{days[200]} to {days[201]} (61 days)" in body
    assert f"Readings run from {days[0]} to {days[-1]}, on 1500 days." in body
    part = dossier_web._measure_part(newest, choice, set())
    assert "when it was 80.0 kg (Apple Health export)" in part and f"{days[200]} to {days[201]} (61 days)" in part


# ---- R85 item 10: the dossier states what it includes, and never drops a selection silently -------------------------------------------------------------

MORE = [
    reading("g1", "2026-09-01T07:00:00+00:00", "96", measure="Glucose", unit="mg/dl"),
    reading("s1", "2026-09-02T07:00:00+00:00", "118", measure="Systolic", unit="mmHg"),
    reading("d1", "2026-09-02T07:00:00+00:00", "76", measure="Diastolic", unit="mmHg"),
    reading("st1", "2026-09-03T07:00:00+00:00", "8200", measure="Steps", unit="count"),
    reading("sl1", "2026-09-04T07:00:00+00:00", "7.5", measure="Sleep", unit="h"),
]


def test_seven_selected_measures_show_which_six_are_included_and_which_is_left_out(health):
    """Only six measures fit in a dossier. The seventh is named as not included and why; it is never dropped without a word."""
    world, core, web, source = health
    world.enable(core, "health")
    assert source.import_owner_health(MORE, lambda commit: (commit(), True)[1]) == 5
    picked = [
        ["Body weight", "kg"],
        ["Resting heart rate", "bpm"],
        ["Glucose", "mg/dl"],
        ["Systolic", "mmHg"],
        ["Diastolic", "mmHg"],
        ["Steps", "count"],
        ["Sleep", "h"],
    ]
    form = {f"metric{index}": json.dumps(pair) for index, pair in enumerate(picked)}
    review = web.call("POST", "/health/dossier", form)
    document = review.split("<article class='dossier'")[1].split("</article>")[0]
    assert document.count("<table>") == 6 and "<h2>Sleep</h2>" not in document
    assert "Measures included: 6 of 7 selected." in document
    assert "Not included: Sleep, h (the dossier takes up to 6 measures)." in document
    assert "<th>Record</th>" in document and "<td>w5</td></tr>" in document
    assert "<td>71.625 kg</td><td>estimated</td>" in document  # the stored value as it was written, not rounded
    assert "<td>715 kg</td>" in document and "Not a possible value" in document  # a marked reading stays in, unchanged


def test_an_unreadable_source_or_measure_is_named_in_the_dossier_and_nothing_is_saved(health):
    """When the medication log, the calendar or one measure cannot be read, the dossier says so for each selection; it is not left out silently."""
    summary = {
        "state": "ready",
        "measures": [
            {"measure": "Body weight", "unit": "kg", "latest": {"value": "71.2", "date": "2026-08-24"}, "count": 6},
            {"measure": "Resting heart rate", "unit": "bpm", "latest": {"value": "61", "date": "2026-10-12"}, "count": 1},
        ],
    }
    form = {
        "metric0": json.dumps(["Body weight", "kg"]),
        "metric1": json.dumps(["Resting heart rate", "bpm"]),
        "med_0": "med-note-0001",
        "cal_0": "cal-1",
    }

    def post(path, body):
        if body["measure"] == "Resting heart rate":
            return None  # the Core did not answer for this measure
        return history_page(WEIGHTS, body, "grant-1")

    def fetch(path):
        return None  # the medication log and the calendar cannot be read

    body, headers = dossier_web.respond("/health/dossier", form, summary, fetch, post, date(2026, 12, 25))
    html_out = body.decode()
    document = html_out.split("<article class='dossier'")[1].split("</article>")[0]
    assert headers == {}
    assert "Measures included: 1 of 2 selected." in document
    assert "Not included: Resting heart rate, bpm (could not be read)." in document
    assert "Medication entries included: 0 of 1 selected." in document and "Your medication log could not be read" in document
    assert "Appointments included: 0 of 1 selected." in document and "Your calendar could not be read" in document
    assert "Medication entries, as I wrote them" not in document and "<h2>Appointments</h2>" not in document
    assert "Something you chose could not be read, so the dossier cannot be saved yet." in html_out
    assert "name='digest'" not in html_out
