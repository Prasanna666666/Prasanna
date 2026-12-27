"""A trip's destination set by one plain sentence in chat. Synthetic trips, a real encrypted Travel store, and the fake weather provider; no network.

A matching sentence sets the destination of exactly one trip; an unknown or ambiguous trip changes nothing and the reply says so; without the
Travel grant nothing is read or changed; and a set destination makes the trip weather fact appear on the next /v1/pages/travel call."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from conftest import KEY, World, grant
from test_api import Harness
from test_trip_weather import HOME, TODAY, FakeProvider, _settings
from test_trip_weather import KEY as WEATHER_KEY

from atlas_core import trip_destination_chat as chat
from atlas_core import trip_weather
from atlas_core.api import CoreApi
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore

LISBON = "my trip to Lisbon is 10 January"
BERLIN = "set the Berlin trip destination to Berlin"


def _store(tmp_path) -> RecordStore:
    store = RecordStore(tmp_path / "records.db", KEY, frozenset({"travel"}))
    store.create(Record("trip-lisbon", "travel", "2027-01-10", "Lisbon city break", {"starts": "2027-01-10T09:00:00+00:00", "journey_status": "planned"}))
    store.create(Record("trip-berlin", "travel", "2027-02-20", "Berlin visit", {"starts": "2027-02-20T09:00:00+00:00", "journey_status": "planned"}))
    store.create(Record("trip-porto", "travel", "2027-03-05", "Porto week", {"starts": "2027-03-05T09:00:00+00:00", "journey_status": "planned"}))
    return store


def _destination(store: RecordStore, record_id: str) -> str | None:
    return store.get(record_id, domain="travel").record.fields.get("destination")


def _facts_from(store: RecordStore, provider: FakeProvider, settings_path) -> list[dict]:
    """The rows the Core's trip weather reads, built the way app.Core._trip_weather builds them, under the Travel grant."""
    rows = [
        {
            "id": stored.record.record_id,
            "title": stored.record.title,
            "starts": stored.record.fields.get("starts"),
            "destination": stored.record.fields.get("destination"),
            "journey_status": stored.record.fields.get("journey_status", "planned"),
        }
        for stored in store.in_domain("travel")
    ]
    return trip_weather.weather_facts(rows, provider, settings_path, TODAY)


def test_a_sentence_sets_the_destination_of_the_matching_trip_by_date(tmp_path):
    store = _store(tmp_path)
    reply = chat.apply(LISBON, store, TODAY, granted=True)
    assert reply == "Destination of Lisbon city break set to Lisbon."
    assert _destination(store, "trip-lisbon") == "Lisbon"
    assert _destination(store, "trip-berlin") is None and _destination(store, "trip-porto") is None  # only the one trip changed


def test_a_sentence_sets_the_destination_of_the_matching_trip_by_name(tmp_path):
    store = _store(tmp_path)
    assert chat.apply(BERLIN, store, TODAY, granted=True) == "Destination of Berlin visit set to Berlin."
    assert _destination(store, "trip-berlin") == "Berlin"
    assert chat.apply("set the destination of the Porto trip to Porto", store, TODAY, granted=True) == "Destination of Porto week set to Porto."
    assert _destination(store, "trip-porto") == "Porto"


@pytest.mark.parametrize(
    "sentence",
    [
        "my trip to Lisbon is 10 January",
        "my trip to Lisbon is 10th January",
        "my trip to Lisbon is January 10",
        "my trip to Lisbon starts 10 Jan 2027",
        "my trip to Lisbon is 2027-01-10",
    ],
)
def test_the_date_forms_all_find_the_same_trip(tmp_path, sentence):
    store = _store(tmp_path)
    assert chat.apply(sentence, store, TODAY, granted=True) == "Destination of Lisbon city break set to Lisbon."
    assert _destination(store, "trip-lisbon") == "Lisbon"


def test_a_sentence_for_an_unknown_trip_changes_nothing_and_says_so(tmp_path):
    store = _store(tmp_path)
    before = [stored.version for stored in store.in_domain("travel")]
    assert chat.apply("my trip to Oslo is 2 May", store, TODAY, granted=True) == "I could not find a trip on 2 May 2027, so nothing changed."
    assert chat.apply("set the Madrid trip destination to Madrid", store, TODAY, granted=True) == "I could not find a trip named Madrid, so nothing changed."
    assert [stored.version for stored in store.in_domain("travel")] == before
    assert all(_destination(store, record_id) is None for record_id in ("trip-lisbon", "trip-berlin", "trip-porto"))


def test_an_ambiguous_name_changes_nothing(tmp_path):
    store = _store(tmp_path)
    store.create(Record("trip-berlin-2", "travel", "2027-04-01", "Berlin again", {"starts": "2027-04-01T09:00:00+00:00", "journey_status": "planned"}))
    assert chat.apply(BERLIN, store, TODAY, granted=True) == "More than one trip matches named Berlin, so nothing changed."
    assert _destination(store, "trip-berlin") is None and _destination(store, "trip-berlin-2") is None


def test_without_the_travel_grant_nothing_is_read_or_changed(tmp_path):
    store = _store(tmp_path)
    assert chat.apply(LISBON, store, TODAY, granted=False) == "The Travel grant is off, so no trip was read or changed."
    assert _destination(store, "trip-lisbon") is None


def test_an_ordinary_sentence_is_not_a_trip_destination_and_changes_nothing(tmp_path):
    store = _store(tmp_path)
    for sentence in ("what is the weather in Lisbon", "set the trip destination to Berlin", "my trip to Lisbon is soon", "trip to x is 2 May"):
        assert chat.apply(sentence, store, TODAY, granted=True) is None
    assert _destination(store, "trip-lisbon") is None


def test_a_destination_must_be_plain_text_of_a_usable_length(tmp_path):
    store = _store(tmp_path)
    assert chat.apply("my trip to X is 10 January", store, TODAY, granted=True) is None  # one letter is not a destination
    assert chat.apply("my trip to Lisbon is 31 February", store, TODAY, granted=True) is None  # not a day that exists
    assert _destination(store, "trip-lisbon") is None


def test_a_day_without_a_year_is_the_next_such_day():
    assert chat.parse("my trip to Lisbon is 10 January", TODAY) == chat.Ask("Lisbon", None, date(2027, 1, 10))
    assert chat.parse("my trip to Lisbon is 20 December", TODAY) == chat.Ask("Lisbon", None, date(2027, 12, 20))  # 20 Dec 2026 has passed
    assert chat.parse("my trip to Lisbon is 28 December", TODAY) == chat.Ask("Lisbon", None, date(2026, 12, 28))


def test_a_set_destination_makes_the_trip_weather_fact_appear_on_the_next_travel_page(tmp_path):
    store = _store(tmp_path)
    settings = _settings(tmp_path)
    provider = FakeProvider()
    w = World(tmp_path, [grant("documents")])
    h = Harness(w, owner=True)
    h.api = CoreApi(w.service, h.registry, w.log, w.clock, check_responses=True, trip_weather=lambda: _facts_from(store, provider, settings))

    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 200 and not any(card["title"] == "Weather at destination" for card in body["insights"])  # no destination yet: no fact

    assert chat.apply(LISBON, store, TODAY, granted=True) == "Destination of Lisbon city break set to Lisbon."
    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 200
    trips = next(visual for visual in body["visuals"] if visual["title"] == "Trips")
    assert trips["items"][0]["value"].startswith("Weather at destination: 12.5 C")
    assert any(card["title"] == "Weather at destination" and card["value"] == "12.5 C" for card in body["insights"])
    assert provider.calls and all(call == ("Lisbon", WEATHER_KEY) for call in provider.calls)  # the destination is looked up
    assert HOME not in str(provider.calls)  # the owner's home city is never sent for a trip


def test_the_chat_line_for_a_trip_sentence_reads_the_travel_records_and_writes_one_edit(monkeypatch):
    """The website's chat path: the same sentence through the Core link (no consent lookup is needed: travel is not a designable source) and one travel.edit call."""
    import atlas_travel_web as travel_web

    records = [
        {"id": "trip-lisbon", "title": "Lisbon city break", "version": 3, "fields": {"starts": "2027-01-10T09:00:00+00:00"}},
        {"id": "trip-berlin", "title": "Berlin visit", "version": 1, "fields": {"starts": "2027-02-20T09:00:00+00:00"}},
    ]
    sent: list[tuple[dict, str]] = []

    def fetch(path):
        return {"records": records} if path == travel_web.TRIPS_PATH else {"sources": ["travel"]}

    def travel_edit(payload, key):
        sent.append((payload, key))
        return {"status": "done", "action_id": "0123456789abcdef"}

    link = SimpleNamespace(fetch=fetch, travel_edit=travel_edit)
    monkeypatch.setattr(travel_web, "datetime", SimpleNamespace(now=lambda tz: SimpleNamespace(astimezone=lambda: SimpleNamespace(date=lambda: TODAY))))
    assert travel_web.trip_destination_reply(link, "what is the weather") is None and sent == []
    reply = travel_web.trip_destination_reply(link, LISBON)
    assert reply == "Destination of Lisbon city break set to Lisbon."
    assert len(sent) == 1 and sent[0][0] == {"id": "trip-lisbon", "expected_version": 3, "fields": {"destination": "Lisbon"}}
    assert sent[0][1].startswith("travel-dest-")
    assert travel_web.trip_destination_reply(link, "my trip to Oslo is 2 May") == "I could not find a trip on 2 May 2027, so nothing changed."
    assert len(sent) == 1  # the unknown trip sent nothing


def test_the_chat_sets_the_destination_even_when_the_consent_list_has_no_travel_source(monkeypatch):
    """Regression: 'travel' is never a designable source, so the chat used to answer 'grant is off' and write nothing. The owner's own local
    trip records are written by the one sentence, and the reply is the one-line confirmation."""
    import atlas_travel_web as travel_web

    records = [{"id": "trip-lisbon", "title": "Lisbon city break", "version": 2, "fields": {"starts": "2027-01-10T09:00:00+00:00"}}]
    sent: list[tuple[dict, str]] = []
    link = SimpleNamespace(
        fetch=lambda path: {"records": records, "next_cursor": None} if path == travel_web.TRIPS_PATH else {"sources": []},
        travel_edit=lambda payload, key: sent.append((payload, key)) or {"status": "done", "action_id": "0123456789abcdef"},
    )
    monkeypatch.setattr(travel_web, "datetime", SimpleNamespace(now=lambda tz: SimpleNamespace(astimezone=lambda: SimpleNamespace(date=lambda: TODAY))))
    assert travel_web.trip_destination_reply(link, LISBON) == "Destination of Lisbon city break set to Lisbon."
    assert sent[0][0] == {"id": "trip-lisbon", "expected_version": 2, "fields": {"destination": "Lisbon"}}
    refused = SimpleNamespace(fetch=link.fetch, travel_edit=lambda payload, key: {"status": "refused"})
    assert travel_web.trip_destination_reply(refused, LISBON) == "The trip changed or Atlas refused the edit, so nothing changed."
