"""Owner weather through Open-Meteo: the WMO code mapping, the cached geocoding, and the closed error answers. A fake fetcher with synthetic
values only; no network. The owner's location and key are synthetic and must never appear in any answer or error."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from atlas_core import app as app_module
from atlas_core.weather import (
    CONFIG_FILE,
    FORECAST_URL,
    GEOCODE_URL,
    LOCATION_CACHE,
    OpenMeteoProvider,
    WeatherError,
    WeatherService,
    condition_for_code,
)

LOCATION = "Testville, Nowhere"
KEY = "none"
NOW = datetime(2026, 12, 27, 10, 30, tzinfo=UTC)


class FakeOpenMeteo:
    """Answers the two Open-Meteo endpoints with synthetic JSON and records every URL it was asked for."""

    def __init__(self, code: int = 3, temperature: float = 4.5, results: list | None = None, fail: Exception | None = None) -> None:
        self.code, self.temperature, self.fail = code, temperature, fail
        self.results = [{"latitude": 51.5, "longitude": 5.25}] if results is None else results
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if self.fail is not None:
            raise self.fail
        if url.startswith(GEOCODE_URL):
            return json.dumps({"results": self.results}).encode()
        if url.startswith(FORECAST_URL):
            return json.dumps({"current": {"time": "2026-12-27T11:30", "temperature_2m": self.temperature, "weather_code": self.code}}).encode()
        raise AssertionError(f"unexpected URL {url}")

    def geocode_calls(self) -> int:
        return sum(1 for u in self.urls if u.startswith(GEOCODE_URL))


def _settings(path, location: str = LOCATION, key: str = KEY) -> None:
    path.write_text(json.dumps({"location": location, "provider_key": key}), encoding="utf-8")


@pytest.mark.parametrize(
    ("code", "condition"),
    [
        (0, "clear"),
        (1, "clear"),
        (2, "cloudy"),
        (3, "cloudy"),
        (45, "fog"),
        (48, "fog"),
        (51, "rain"),
        (63, "rain"),
        (67, "rain"),
        (81, "rain"),
        (71, "snow"),
        (77, "snow"),
        (86, "snow"),
        (95, "storm"),
        (99, "storm"),
        (4, "other"),
        (100, "other"),
        (-1, "other"),
    ],
)
def test_wmo_weather_codes_map_to_the_closed_conditions(code, condition):
    assert condition_for_code(code) == condition


def test_a_reading_is_built_from_the_geocoded_coordinates_and_the_current_forecast(tmp_path):
    fake = FakeOpenMeteo(code=63, temperature=7.25)
    provider = OpenMeteoProvider(fake, tmp_path / LOCATION_CACHE, now=lambda: NOW)
    reading = provider.current(LOCATION, KEY)
    assert (reading.temperature_c, reading.condition, reading.observed_at) == (7.25, "rain", "2026-12-27T10:30:00Z")
    forecast = parse_qs(urlsplit(fake.urls[1]).query)
    assert fake.urls[1].startswith(FORECAST_URL)
    assert forecast["current"] == ["temperature_2m,weather_code"]
    assert forecast["latitude"] == ["51.5"] and forecast["longitude"] == ["5.2"]  # an area of about 10 km, never the exact point


def test_the_geocoding_result_is_cached_once_and_reused_for_the_same_location(tmp_path):
    fake = FakeOpenMeteo()
    cache = tmp_path / LOCATION_CACHE
    provider = OpenMeteoProvider(fake, cache, now=lambda: NOW)
    provider.current(LOCATION, KEY)
    provider.current(LOCATION, KEY)
    assert fake.geocode_calls() == 1
    assert json.loads(cache.read_text()) == {"location": LOCATION, "latitude": 51.5, "longitude": 5.25}
    assert parse_qs(urlsplit(fake.urls[0]).query)["count"] == ["1"]


def test_a_changed_location_geocodes_again(tmp_path):
    fake = FakeOpenMeteo()
    provider = OpenMeteoProvider(fake, tmp_path / LOCATION_CACHE, now=lambda: NOW)
    provider.current(LOCATION, KEY)
    provider.current("Othertown, Elsewhere", KEY)
    assert fake.geocode_calls() == 2


def test_a_damaged_cache_is_ignored_and_rewritten(tmp_path):
    cache = tmp_path / LOCATION_CACHE
    cache.write_text("{not json", encoding="utf-8")
    fake = FakeOpenMeteo()
    OpenMeteoProvider(fake, cache, now=lambda: NOW).current(LOCATION, KEY)
    assert fake.geocode_calls() == 1
    assert json.loads(cache.read_text())["latitude"] == 51.5


def test_a_provider_failure_is_provider_error_and_carries_no_provider_text(tmp_path):
    secret_text = f"refused {KEY} for {LOCATION} at 51.5"
    fake = FakeOpenMeteo(fail=RuntimeError(secret_text))
    provider = OpenMeteoProvider(fake, tmp_path / LOCATION_CACHE, now=lambda: NOW)
    with pytest.raises(WeatherError) as raised:
        provider.current(LOCATION, KEY)
    assert str(raised.value) == "provider_error"
    assert secret_text not in repr(raised.value)
    path = tmp_path / CONFIG_FILE
    _settings(path)
    answer = WeatherService(path, provider).status()
    assert answer == {"status": "provider_error"}
    assert LOCATION not in json.dumps(answer) and KEY not in json.dumps(answer)


@pytest.mark.parametrize("results", [[], "not-a-list", [{"latitude": "north", "longitude": 5.0}], [{"longitude": 5.0}]])
def test_an_unknown_or_malformed_location_is_provider_error(tmp_path, results):
    provider = OpenMeteoProvider(FakeOpenMeteo(results=results), tmp_path / LOCATION_CACHE, now=lambda: NOW)
    with pytest.raises(WeatherError, match=r"^provider_error$"):
        provider.current(LOCATION, KEY)
    assert not (tmp_path / LOCATION_CACHE).exists()


@pytest.mark.parametrize("code", ["3", True, None])
def test_a_malformed_weather_code_is_provider_error(tmp_path, code):
    fake = FakeOpenMeteo()
    original = fake.__call__

    def bad(url: str) -> bytes:
        if url.startswith(FORECAST_URL):
            return json.dumps({"current": {"temperature_2m": 3.0, "weather_code": code}}).encode()
        return original(url)

    with pytest.raises(WeatherError, match=r"^provider_error$"):
        OpenMeteoProvider(bad, tmp_path / LOCATION_CACHE, now=lambda: NOW).current(LOCATION, KEY)


def test_without_a_key_or_a_location_the_answer_is_not_configured_and_nothing_is_fetched(tmp_path):
    fake = FakeOpenMeteo()
    provider = OpenMeteoProvider(fake, tmp_path / LOCATION_CACHE, now=lambda: NOW)
    path = tmp_path / CONFIG_FILE
    for location, key in ((LOCATION, ""), ("", KEY), ("   ", KEY)):
        _settings(path, location, key)
        assert WeatherService(path, provider).status() == {"status": "not_configured"}
    path.unlink()
    assert WeatherService(path, provider).status() == {"status": "not_configured"}
    assert fake.urls == []


def test_the_real_fetch_refuses_a_non_200_answer_without_its_text(monkeypatch):
    monkeypatch.setattr(app_module, "connector_request", lambda *args, **kwargs: (503, b"upstream text"))
    with pytest.raises(WeatherError) as raised:
        app_module._open_meteo_fetch(FORECAST_URL + "?latitude=1")
    assert str(raised.value) == "provider_error"


def test_the_real_fetch_returns_the_body_of_a_200_answer(monkeypatch):
    seen = {}

    def fake_request(method, url, headers, body, *, require_public=False, before_send=None):
        seen.update(method=method, url=url, require_public=require_public)
        return 200, b"{}"

    monkeypatch.setattr(app_module, "connector_request", fake_request)
    assert app_module._open_meteo_fetch(GEOCODE_URL + "?name=x") == b"{}"
    assert seen == {"method": "GET", "url": GEOCODE_URL + "?name=x", "require_public": True}
