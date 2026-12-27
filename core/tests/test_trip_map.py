"""Trip map pins on the Travel page. Synthetic trips and a fake geocoder only; no network.

A trip with a destination geocodes once and its coordinates are cached by destination name (a second answer makes no provider call); a failed
geocode omits that trip's pin and invents no coordinates; the map visual appears on the Travel page only when a trip has a destination that
geocodes; only the destination name is sent to the geocoding service; without the Travel grant nothing is read or sent; a paired phone keeps
the Travel refusal."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from conftest import World, grant
from test_api import Harness

from atlas_core import pages, trip_weather
from atlas_core.api import CoreApi
from atlas_core.app import Core
from atlas_core.weather import GEOCODE_URL

TODAY = date(2026, 12, 27)
SECRET_KEY = "SYNTHETIC-KEY-0003"
PLACES = {
    "Lisbon": (38.72, -9.14),
    "Porto": (41.15, -8.61),
}
ROWS = [
    {"id": "trip-lisbon", "title": "Lisbon city break", "starts": "2027-01-10T09:00:00+00:00", "destination": "Lisbon", "journey_status": "planned"},
    {"id": "trip-porto", "title": "Porto weekend", "starts": "", "destination": "Porto", "journey_status": "planned"},
    {"id": "trip-nowhere", "title": "No destination", "starts": "2027-02-01T09:00:00+00:00", "destination": "  ", "journey_status": "planned"},
    {"id": "trip-unknown", "title": "Unknown place", "starts": "2027-03-01T09:00:00+00:00", "destination": "Zzyzx Nowhere", "journey_status": "planned"},
    {"id": "trip-visited", "title": "Visited", "starts": "2027-04-01T09:00:00+00:00", "destination": "Lisbon", "journey_status": "visited"},
]


class FakeGeocoder:
    """Answers Open-Meteo geocoding for the synthetic places above; any other name has no match. Records every URL it was asked for."""

    def __init__(self, places: dict[str, tuple[float, float]] = PLACES, fail: bool = False) -> None:
        self.places, self.fail, self.urls = places, fail, []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if self.fail:
            raise OSError("refused by the synthetic geocoder")
        name = parse_qs(urlsplit(url).query)["name"][0]
        if name not in self.places:
            return json.dumps({"generationtime_ms": 0.1}).encode()  # no "results": no match
        latitude, longitude = self.places[name]
        return json.dumps({"results": [{"name": name, "latitude": latitude, "longitude": longitude}]}).encode()


def _places_path(folder):
    return folder / trip_weather.PLACES_FILE


def _pins(folder, geocoder, rows=ROWS, facts=()):
    return trip_weather.map_pins(rows, list(facts), geocoder, _places_path(folder))


def test_a_destination_geocodes_once_and_is_cached_by_name(tmp_path):
    geocoder = FakeGeocoder()
    rows = [row for row in ROWS if row["id"] != "trip-unknown"]  # a name with no match is not cached, so it is asked again by design
    first = _pins(tmp_path, geocoder, rows=rows)
    assert [pin["id"] for pin in first] == ["trip-lisbon", "trip-porto"]  # dated trips first, the undated Porto trip last; the blank and visited ones are out
    assert len(geocoder.urls) == 2  # one request per destination name; the visited trip is not planned, so it is not asked
    cache = json.loads(_places_path(tmp_path).read_text(encoding="utf-8"))
    assert cache == {"Lisbon": {"latitude": 38.72, "longitude": -9.14}, "Porto": {"latitude": 41.15, "longitude": -8.61}}

    second = _pins(tmp_path, geocoder, rows=rows)
    assert second == first
    assert len(geocoder.urls) == 2  # the second answer made no provider call: the cache answered


def test_a_failed_geocode_omits_that_pin_and_invents_no_coordinates(tmp_path):
    geocoder = FakeGeocoder()
    pins = _pins(tmp_path, geocoder)
    assert "trip-unknown" not in [pin["id"] for pin in pins]  # no match for "Zzyzx Nowhere": no pin
    cache = json.loads(_places_path(tmp_path).read_text(encoding="utf-8"))
    assert "Zzyzx Nowhere" not in cache  # a failure is not cached, so it is asked again later and never stored as a place

    offline = tmp_path / "offline"
    offline.mkdir()
    assert _pins(offline, FakeGeocoder(fail=True)) == []  # a provider failure with no cache: no pin at all, and no error text is kept
    assert not _places_path(offline).exists()
    place_of = {"trip-lisbon": "Lisbon", "trip-porto": "Porto"}
    for pin in pins:
        assert (pin["latitude"], pin["longitude"]) == PLACES[place_of[pin["id"]]]  # the coordinates are the geocoder's, never invented


def test_only_the_destination_name_leaves_the_core(tmp_path):
    geocoder = FakeGeocoder()
    _pins(tmp_path, geocoder, facts=[{"trip": "trip-lisbon", "temperature_c": 12.5, "condition": "cloudy"}])
    assert geocoder.urls
    for url in geocoder.urls:
        assert url.startswith(GEOCODE_URL + "?")
        query = parse_qs(urlsplit(url).query)
        assert set(query) == {"name", "count"}  # the name and the result count, nothing else
        assert query["name"][0] in {"Lisbon", "Porto", "Zzyzx Nowhere"}  # destination names only
    sent = json.dumps(geocoder.urls)
    for private in ("trip-lisbon", "city break", "2027-01-10", "12.5", "cloudy", "Porto weekend", SECRET_KEY):
        assert private not in sent


def test_the_map_pin_carries_the_trip_dates_and_the_weather_line(tmp_path):
    facts = [{"trip": "trip-lisbon", "temperature_c": 12.5, "condition": "cloudy"}]
    pins = _pins(tmp_path, FakeGeocoder(), facts=facts)
    lisbon = next(pin for pin in pins if pin["id"] == "trip-lisbon")
    assert lisbon == {
        "id": "trip-lisbon",
        "title": "Lisbon city break",
        "latitude": 38.72,
        "longitude": -9.14,
        "detail": "2027-01-10 · 12.5 C, cloudy",
    }
    porto = next(pin for pin in pins if pin["id"] == "trip-porto")
    assert porto["detail"] == "no date"  # no weather fact for it: the detail says only what is known


def _harness(tmp_path, pins_for, *, owner: bool = True) -> Harness:
    w = World(tmp_path, [grant("documents")])
    h = Harness(w, owner=owner)
    h.api = CoreApi(w.service, h.registry, w.log, w.clock, check_responses=True, trip_weather=list, trip_map=pins_for)
    return h


def test_the_map_visual_is_on_the_travel_page_when_a_trip_has_a_destination(tmp_path):
    geocoder = FakeGeocoder()
    h = _harness(tmp_path, lambda facts: _pins(tmp_path, geocoder, facts=facts))
    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 200
    maps = [visual for visual in body["visuals"] if visual["kind"] == "map"]
    assert len(maps) == 1
    assert maps[0]["title"] == "Trips on the map"
    assert [item["id"] for item in maps[0]["items"]] == ["trip-lisbon", "trip-porto"]
    assert set(maps[0]["items"][0]) == {"id", "title", "latitude", "longitude", "detail"}


def test_no_map_visual_when_no_trip_has_a_destination_that_geocodes(tmp_path):
    rows_without_destinations = [dict(row, destination="") for row in ROWS]
    h = _harness(tmp_path, lambda facts: _pins(tmp_path, FakeGeocoder(), rows=rows_without_destinations, facts=facts))
    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 200
    assert all(visual["kind"] != "map" for visual in body["visuals"])


def test_the_map_is_not_on_other_pages(tmp_path):
    visuals = pages.build("money", {"trip_map": [{"id": "t", "title": "T", "latitude": 1.0, "longitude": 2.0, "detail": "d"}]}, [])
    assert visuals["visuals"] == []
    today = pages.build("today", {"trip_map": [{"id": "t", "title": "T", "latitude": 1.0, "longitude": 2.0, "detail": "d"}]}, [])
    assert all(visual["kind"] != "map" for visual in today["visuals"])


def test_a_paired_phone_is_still_refused_the_travel_page(tmp_path):
    h = _harness(tmp_path, lambda facts: _pins(tmp_path, FakeGeocoder(), facts=facts), owner=False)
    status, body = h.json("GET", "/v1/pages/travel", version="1.1")
    assert status == 403 and "Trips on the map" not in json.dumps(body)


def test_without_the_travel_grant_no_trip_is_read_or_geocoded(tmp_path):
    geocoder = FakeGeocoder()
    stored = [SimpleNamespace(record=SimpleNamespace(record_id=row["id"], title=row["title"], fields=row)) for row in ROWS]
    fake = SimpleNamespace(
        edits=SimpleNamespace(in_domain=lambda domain: stored),
        access=SimpleNamespace(grant_id=lambda source: None),  # no Travel grant
        clock=lambda: TODAY,
        config=SimpleNamespace(timezone=None, data_dir=tmp_path),
        _place_fetch=geocoder,
    )
    assert Core._trip_map(fake, []) == []
    assert geocoder.urls == [] and not _places_path(tmp_path).exists()
    fake.access = SimpleNamespace(grant_id=lambda source: "grant-travel-01")  # with the grant the Lisbon and Porto trips get pins
    assert [pin["id"] for pin in Core._trip_map(fake, [])] == ["trip-lisbon", "trip-porto"]
    assert geocoder.urls  # and the destination names were asked for
