"""Owner weather (GET /v1/weather): a closed status, never invented numbers. A fake provider with synthetic values only; no network. The owner's
location and provider key are synthetic and must never appear in any answer."""

from __future__ import annotations

import json

import pytest
from conftest import World, grant
from test_api import Harness

from atlas_core.api import CoreApi
from atlas_core.weather import CONFIG_FILE, WeatherError, WeatherReading, WeatherService, WeatherSettings, load_settings

LOCATION = "Testville"
KEY = "SYNTHETIC-KEY-0001"


class FakeProvider:
    def __init__(self, reading: WeatherReading | None = None, error: str | None = None) -> None:
        self.reading, self.error, self.calls = reading, error, []

    def current(self, location: str, key: str) -> WeatherReading:
        self.calls.append((location, key))
        if self.error is not None:
            raise WeatherError(f"provider refused {key} for {location}")  # deliberately carries secrets: the service must drop it
        assert self.reading is not None
        return self.reading


def _settings(path, location: str = LOCATION, key: str = KEY) -> None:
    path.write_text(json.dumps({"location": location, "provider_key": key}), encoding="utf-8")


def _harness(tmp_path, weather: WeatherService | None, *, owner: bool = True) -> Harness:
    w = World(tmp_path, [grant("documents")])
    h = Harness(w, owner=owner)
    if weather is not None:
        h.api = CoreApi(w.service, h.registry, w.log, w.clock, check_responses=True, weather=weather.status)
    return h


def test_with_no_provider_configured_the_route_answers_not_configured_and_no_numbers(tmp_path):
    h = _harness(tmp_path, None)
    status, body = h.json("GET", "/v1/weather", version="1.1")
    assert status == 200
    assert body == {"status": "not_configured"}


def test_with_a_provider_but_no_owner_settings_nothing_is_read_and_the_answer_is_not_configured(tmp_path):
    provider = FakeProvider(WeatherReading(12.5, "cloudy", "2026-01-01T00:00:00Z"))
    h = _harness(tmp_path, WeatherService(tmp_path / CONFIG_FILE, provider))
    status, body = h.json("GET", "/v1/weather", version="1.1")
    assert (status, body) == (200, {"status": "not_configured"})
    assert provider.calls == []


def test_a_damaged_or_incomplete_settings_file_is_not_configured(tmp_path):
    provider = FakeProvider(WeatherReading(12.5, "cloudy", "2026-01-01T00:00:00Z"))
    path = tmp_path / CONFIG_FILE
    for text in (
        "{not json",
        json.dumps({"provider_key": KEY}),
        json.dumps({"location": LOCATION, "provider_key": " "}),
        json.dumps({"location": "", "provider_key": KEY}),
        json.dumps(["x"]),
    ):
        path.write_text(text, encoding="utf-8")
        assert WeatherService(path, provider).status() == {"status": "not_configured"}
    assert provider.calls == []


def test_configured_returns_the_provider_reading_and_never_the_location_or_key(tmp_path):
    provider = FakeProvider(WeatherReading(12.5, "cloudy", "2026-01-01T00:00:00Z"))
    path = tmp_path / CONFIG_FILE
    _settings(path)
    h = _harness(tmp_path, WeatherService(path, provider))
    status, body = h.json("GET", "/v1/weather", version="1.1")
    assert status == 200
    assert body == {
        "status": "ok",
        "temperature_c": 12.5,
        "condition": "cloudy",
        "observed_at": "2026-01-01T00:00:00Z",
    }
    assert provider.calls == [(LOCATION, KEY)]
    text = json.dumps(body)
    assert LOCATION not in text and KEY not in text


def test_a_provider_error_is_the_closed_status_and_its_text_is_dropped(tmp_path):
    provider = FakeProvider(error="boom")
    path = tmp_path / CONFIG_FILE
    _settings(path)
    h = _harness(tmp_path, WeatherService(path, provider))
    status, body = h.json("GET", "/v1/weather", version="1.1")
    assert status == 200
    assert body == {"status": "provider_error"}
    assert KEY not in json.dumps(body) and LOCATION not in json.dumps(body)


@pytest.mark.parametrize(
    "reading",
    [
        WeatherReading(float("nan"), "clear", "2026-01-01T00:00:00Z"),  # not finite
        WeatherReading(500.0, "clear", "2026-01-01T00:00:00Z"),  # outside the plausible range
        WeatherReading(10.0, "sunny-ish text", "2026-01-01T00:00:00Z"),  # a condition outside the closed list
    ],
)
def test_an_implausible_provider_reading_is_a_provider_error_not_a_number(tmp_path, reading):
    path = tmp_path / CONFIG_FILE
    _settings(path)
    assert WeatherService(path, FakeProvider(reading)).status() == {"status": "provider_error"}


def test_the_settings_repr_never_shows_the_key(tmp_path):
    settings = WeatherSettings(LOCATION, KEY)
    assert KEY not in repr(settings) and LOCATION not in repr(settings)


def test_a_missing_settings_file_is_not_configured(tmp_path):
    assert load_settings(tmp_path / CONFIG_FILE) is None


def test_a_non_owner_is_refused_and_a_wrong_method_is_405(tmp_path):
    path = tmp_path / CONFIG_FILE
    _settings(path)
    h = _harness(tmp_path, WeatherService(path, FakeProvider(WeatherReading(1.0, "clear", "2026-01-01T00:00:00Z"))), owner=False)
    assert h.json("GET", "/v1/weather", version="1.1")[0] == 403
    assert h.json("POST", "/v1/weather", {}, version="1.1")[0] == 405
