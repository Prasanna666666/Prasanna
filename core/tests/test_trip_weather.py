"""Weather at a trip's destination. Synthetic trips and a fake provider only; no network.

A trip with a destination and a date gets one fact computed by code; a trip with no date or no destination gets none; without the Travel
grant there is none; a provider error shows no weather and no text; the model cannot change a temperature. The owner's home city is never
sent to the provider for a trip."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from conftest import World, grant
from test_api import Harness

from atlas_core import insights, pages, trip_weather
from atlas_core.api import CoreApi
from atlas_core.app import Core
from atlas_core.weather import CONFIG_FILE, WeatherError, WeatherReading

TODAY = date(2026, 12, 27)
KEY = "SYNTHETIC-KEY-0002"
HOME = "Synthetic Home City"
READING = WeatherReading(12.5, "cloudy", "2027-01-10T00:00:00Z")

ROWS = [
    {"id": "trip-lisbon", "title": "Lisbon city break", "starts": "2027-01-10T09:00:00+00:00", "destination": "Lisbon", "journey_status": "planned"},
    {"id": "trip-undated", "title": "Undated", "starts": "", "destination": "Porto", "journey_status": "planned"},
    {"id": "trip-nowhere", "title": "No destination", "starts": "2027-02-01T09:00:00+00:00", "destination": "  ", "journey_status": "planned"},
    {"id": "trip-past", "title": "Past", "starts": "2026-12-01T09:00:00+00:00", "destination": "Oslo", "journey_status": "planned"},
    {"id": "trip-visited", "title": "Visited", "starts": "2027-03-01T09:00:00+00:00", "destination": "Rome", "journey_status": "visited"},
]


class FakeProvider:
    def __init__(self, reading: WeatherReading | None = READING, error: str | None = None) -> None:
        self.reading, self.error, self.calls = reading, error, []

    def current(self, location: str, key: str) -> WeatherReading:
        self.calls.append((location, key))
        if self.error is not None:
            raise WeatherError(f"refused {key} for {location}")  # carries the key and place on purpose: it must be dropped
        assert self.reading is not None
        return self.reading


def _settings(folder) -> object:
    path = folder / CONFIG_FILE
    path.write_text(json.dumps({"location": HOME, "provider_key": KEY}), encoding="utf-8")
    return path


def _facts(folder, provider, rows=ROWS):
    return trip_weather.weather_facts(rows, provider, _settings(folder), TODAY)


def _port(facts):
    return lambda: facts


def _harness(tmp_path, facts, *, owner: bool = True) -> Harness:
    w = World(tmp_path, [grant("documents")])
    h = Harness(w, owner=owner)
    h.api = CoreApi(w.service, h.registry, w.log, w.clock, check_responses=True, trip_weather=_port(facts))
    return h


def test_a_trip_with_a_destination_and_a_date_gets_the_weather_fact(tmp_path):
    provider = FakeProvider()
    facts = _facts(tmp_path, provider, ROWS[:1])
    assert facts == [
        {"trip": "trip-lisbon", "title": "Lisbon city break", "destination": "Lisbon", "days_until": 14, "temperature_c": 12.5, "condition": "cloudy"}
    ]
    assert provider.calls == [("Lisbon", KEY)]  # the destination is looked up; the owner's home city is never sent for a trip


def test_a_trip_with_no_date_or_no_destination_gets_none(tmp_path):
    provider = FakeProvider()
    assert _facts(tmp_path, provider, [ROWS[1], ROWS[2]]) == []
    assert provider.calls == []


def test_past_visited_and_unknown_trips_get_none_and_nearest_comes_first(tmp_path):
    provider = FakeProvider()
    later = {"id": "trip-later", "title": "Later", "starts": "2027-04-01T09:00:00+00:00", "destination": "Oslo", "journey_status": "planned"}
    facts = _facts(tmp_path, provider, ROWS + [later])
    assert [fact["trip"] for fact in facts] == ["trip-lisbon", "trip-later"]
    assert provider.calls == [("Lisbon", KEY), ("Oslo", KEY)]


def test_with_no_provider_or_no_saved_key_no_trip_gets_weather(tmp_path):
    provider = FakeProvider()
    assert trip_weather.weather_facts(ROWS, None, _settings(tmp_path), TODAY) == []
    assert trip_weather.weather_facts(ROWS, provider, tmp_path / "absent.json", TODAY) == []
    assert provider.calls == []


def test_a_provider_error_shows_no_weather_and_no_text(tmp_path):
    facts = _facts(tmp_path, FakeProvider(error="boom"))
    assert facts == []
    cards = insights.compute_cards(trips=facts)
    assert not any(card["title"] == "Weather at destination" for card in cards)
    body = pages.build("travel", {"trips": facts}, cards)
    assert body["visuals"] == [] and all(card["title"] != "Weather at destination" for card in body["insights"])
    assert KEY not in json.dumps([facts, cards, body]) and "Lisbon" not in json.dumps([facts, cards, body])


@pytest.mark.parametrize("reading", [WeatherReading(float("nan"), "clear", "x"), WeatherReading(500.0, "clear", "x"), WeatherReading(10.0, "sunny text", "x")])
def test_an_implausible_reading_gives_no_fact(tmp_path, reading):
    assert _facts(tmp_path, FakeProvider(reading)) == []


def test_the_insight_card_and_the_trip_item_carry_the_computed_fact(tmp_path):
    facts = _facts(tmp_path, FakeProvider(), ROWS[:1])
    cards = insights.compute_cards(trips=facts)
    card = next(card for card in cards if card["title"] == "Weather at destination")
    assert card["value"] == "12.5 C"
    assert card["detail"] == "Cloudy in Lisbon · 14 days to go"
    body = pages.build("travel", {"trips": facts}, cards)
    trips = next(visual for visual in body["visuals"] if visual["title"] == "Trips")
    assert trips["items"] == [{"label": "Lisbon city break", "value": "Weather at destination: 12.5 C, cloudy · 14 days to go"}]


def test_a_fact_is_today_on_the_day_and_singular_for_one_day():
    assert trip_weather.days_text({"days_until": 0}) == "today"
    assert trip_weather.days_text({"days_until": 1}) == "1 day to go"


def test_the_model_cannot_change_a_temperature(tmp_path):
    cards = insights.compute_cards(trips=_facts(tmp_path, FakeProvider(), ROWS[:1]))
    changed = insights.apply_wording(cards, "1|Weather at destination|13.0 C and sunny")
    assert changed[0]["value"] == "12.5 C" and changed[0]["detail"] == cards[0]["detail"]  # 13.0 was not computed: the code wording stays
    reworded = insights.apply_wording(cards, "1|Lisbon trip weather|12.5 C, cloudy, 14 days to go")
    assert reworded[0]["value"] == "12.5 C" and reworded[0]["title"] == "Lisbon trip weather"  # a wording change with the same numbers is kept


def test_owner_sees_the_trip_fact_on_the_travel_page_and_in_the_insight_cards(tmp_path):
    h = _harness(tmp_path, _facts(tmp_path, FakeProvider(), ROWS[:1]))
    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 200
    assert any(visual["title"] == "Trips" and visual["items"][0]["value"].startswith("Weather at destination: 12.5 C") for visual in body["visuals"])
    assert any(card["title"] == "Weather at destination" and card["value"] == "12.5 C" for card in body["insights"])
    status, cards = h.json("GET", "/v1/insights", version="1.1")
    assert status == 200 and any(card["title"] == "Weather at destination" for card in cards["cards"])


def test_a_paired_phone_gets_no_trip_weather_on_the_travel_page(tmp_path):
    h = _harness(tmp_path, _facts(tmp_path, FakeProvider(), ROWS[:1]), owner=False)
    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 403 and "Trips" not in json.dumps(body)  # the route refuses the travel page to a device whose policy does not allow travel


def test_no_travel_grant_on_the_core_gives_no_trip_weather(tmp_path):
    provider = FakeProvider()
    settings = _settings(tmp_path)
    stored = [SimpleNamespace(record=SimpleNamespace(record_id=row["id"], title=row["title"], fields=row)) for row in ROWS[:1]]
    fake = SimpleNamespace(
        _weather_provider=provider,
        edits=SimpleNamespace(in_domain=lambda domain: stored),
        access=SimpleNamespace(grant_id=lambda source: None),  # no Travel grant
        clock=lambda: datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc),
        config=SimpleNamespace(timezone=None, data_dir=tmp_path),
    )
    assert Core._trip_weather(fake) == []
    assert provider.calls == []
    fake.access = SimpleNamespace(grant_id=lambda source: "grant-travel-01")  # with the grant the same trip is read
    assert [fact["trip"] for fact in Core._trip_weather(fake)] == ["trip-lisbon"]
    assert provider.calls == [("Lisbon", KEY)] and settings.exists()
