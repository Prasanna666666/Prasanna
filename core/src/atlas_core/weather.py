"""Owner weather: a read-only provider interface behind GET /v1/weather.

Atlas never invents weather. With no provider wired in, or with no owner location or provider key saved, the answer is the closed
status `not_configured` and carries no numbers. The owner's location and provider key are read from one owner config file under the
data folder (`weather.json`, owner-readable only). Neither value is returned, logged or put in an error message. This module makes no
network call itself: the network fetch is injected. `OpenMeteoProvider` (Open-Meteo, no key) is the provider the app wires in; the app supplies
the fetch function, so this module imports no network library.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode

NOT_CONFIGURED, OK, PROVIDER_ERROR = "not_configured", "ok", "provider_error"
STATUSES = (NOT_CONFIGURED, OK, PROVIDER_ERROR)  # closed: the route answers one of these and nothing else
CONDITIONS = ("clear", "cloudy", "rain", "snow", "fog", "storm", "other")  # closed categories: a provider text is never returned
COLDEST_C, HOTTEST_C = -90.0, 60.0  # a reading outside what the Earth has seen is refused
MIN_LOCATION, MAX_LOCATION, MAX_KEY = 2, 80, 256  # characters
CONFIG_FILE = "weather.json"  # under the data folder: {"location": "...", "provider_key": "..."}
LOCATION_CACHE = "weather_location.json"  # under the data folder: the geocoded latitude and longitude of the saved location
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
Fetch = Callable[[str], bytes]  # GET a URL and return the body; raises on any failure


class WeatherError(Exception):
    """A provider could not answer. Its text is never shown or logged, so it must not carry the key or the location."""


@dataclass(frozen=True)
class WeatherReading:
    temperature_c: float
    condition: str
    observed_at: str


class WeatherProvider(Protocol):
    """The provider interface. An implementation reads the current weather for an owner location with the owner's key."""

    def current(self, location: str, key: str) -> WeatherReading: ...


@dataclass(frozen=True)
class WeatherSettings:
    location: str
    key: str

    def __repr__(self) -> str:  # never show the key in a debug print or a traceback
        return "WeatherSettings(location=<owner>, key=<redacted>)"


def load_settings(path: Path) -> WeatherSettings | None:
    """Read the owner's location and key. A missing, damaged or incomplete file means not configured; it is never an error."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    location, key = value.get("location"), value.get("provider_key", "none")  # the wired provider, Open-Meteo, needs no key
    if not isinstance(location, str) or not MIN_LOCATION <= len(location.strip()) <= MAX_LOCATION:
        return None
    if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY:
        return None
    return WeatherSettings(location.strip(), key.strip())


MIN_TEMPERATURE_C, MAX_TEMPERATURE_C = -90.0, 60.0
MAX_OBSERVED_LENGTH = 40
HTTP_OK = 200


def _reading_ok(reading: WeatherReading) -> bool:
    return (
        isinstance(reading, WeatherReading)
        and isinstance(reading.temperature_c, float)
        and math.isfinite(reading.temperature_c)
        and MIN_TEMPERATURE_C <= reading.temperature_c <= MAX_TEMPERATURE_C
        and reading.condition in CONDITIONS
        and isinstance(reading.observed_at, str)
        and 0 < len(reading.observed_at) <= MAX_OBSERVED_LENGTH
    )


CACHE_SECONDS = 900  # the weather on Today is asked for at most every fifteen minutes, however often the page is opened
FORECAST_DAYS = 4
EXTRAS = {"feels_low_c": "apparent_temperature_min", "wind_kmh": "wind_speed_10m_max", "uv_index": "uv_index_max"}  # what to wear; a missing one is left out


def _days_ok(days: Any) -> list[dict[str, Any]]:
    """The forecast days that hold only finite, plausible figures and closed words; any other is dropped."""
    out = []
    for day in days:
        try:
            low, high, rain = _finite(day["low_c"]), _finite(day["high_c"]), day["rain_percent"]
            date.fromisoformat(day["day"])
        except (KeyError, TypeError, ValueError, WeatherError):
            continue
        rain_ok = rain is None or (isinstance(rain, int) and not isinstance(rain, bool) and 0 <= rain <= 100)  # noqa: PLR2004
        if MIN_TEMPERATURE_C <= low <= high <= MAX_TEMPERATURE_C and rain_ok and day["condition"] in CONDITIONS:
            extra = {name: day[name] for name in EXTRAS if isinstance(day.get(name), float) and MIN_TEMPERATURE_C <= day[name] <= 400}  # noqa: PLR2004
            out.append(extra | {"day": day["day"], "low_c": low, "high_c": high, "rain_percent": rain, "condition": day["condition"]})
    return out


class WeatherService:
    """Answers GET /v1/weather. Without a provider, or without saved settings, nothing is read and nothing is invented."""

    def __init__(self, settings_path: Path, provider: WeatherProvider | None = None) -> None:
        self._path, self._provider = settings_path, provider
        self._kept: tuple[float, str, dict[str, Any]] | None = None  # (when, place, the answer)
        self._lock = threading.Lock()

    def day(self) -> dict[str, Any]:
        """The reading now and the days ahead, for Today. Kept for a quarter of an hour; the status alone when nothing can be read."""
        settings = load_settings(self._path)
        forecast = getattr(self._provider, "forecast", None)
        if settings is None or forecast is None:
            return self.status()
        with self._lock:
            if self._kept is not None and self._kept[1] == settings.location and time.monotonic() - self._kept[0] < CACHE_SECONDS:
                return self._kept[2]
            try:
                reading, days = forecast(settings.location)
            except Exception:  # noqa: BLE001 - the same closed answer as status(); the text is dropped
                return {"status": PROVIDER_ERROR}
            if not _reading_ok(reading):
                return {"status": PROVIDER_ERROR}
            answer = {"status": OK, "temperature_c": reading.temperature_c, "condition": reading.condition, "days": _days_ok(days)}
            self._kept = (time.monotonic(), settings.location, answer)
            return answer

    def status(self) -> dict[str, Any]:
        settings = load_settings(self._path)
        if self._provider is None or settings is None:
            return {"status": NOT_CONFIGURED}
        try:
            reading = self._provider.current(settings.location, settings.key)
        except Exception:  # noqa: BLE001 - any provider failure is the same closed answer; its text may hold the key, so it is dropped
            return {"status": PROVIDER_ERROR}
        if not _reading_ok(reading):
            return {"status": PROVIDER_ERROR}
        return {
            "status": OK,
            "temperature_c": reading.temperature_c,
            "condition": reading.condition,
            "observed_at": reading.observed_at,
        }


_CONDITION_BY_CODE: dict[int, str] = {
    **dict.fromkeys((0, 1), "clear"),
    **dict.fromkeys((2, 3), "cloudy"),
    **dict.fromkeys((45, 48), "fog"),
    **dict.fromkeys((*range(51, 68), *range(80, 83)), "rain"),  # drizzle, rain, freezing rain and rain showers
    **dict.fromkeys((*range(71, 78), 85, 86), "snow"),  # snow and snow showers
    **dict.fromkeys((95, 96, 99), "storm"),
}


def condition_for_code(code: int) -> str:
    """Map a WMO weather code (as Open-Meteo reports it) to the closed condition list. Unknown codes are `other`."""
    return _CONDITION_BY_CODE.get(code, "other")


def _finite(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise WeatherError("provider_error")
    return float(value)


def geocode(place: str, fetch: Fetch) -> tuple[float, float]:
    """Open-Meteo geocoding of one place name: the first match's latitude and longitude. Only the name before the first comma is sent.
    Any failure, including no match, is a WeatherError with no text from the provider or the place; no coordinates are ever invented."""
    name = place.split(",", maxsplit=1)[0].strip()
    if not name or any(ch.isdigit() for ch in name):  # a number means a street address or a post code: that is personal and is never sent
        raise WeatherError("provider_error")
    try:
        body = json.loads(fetch(GEOCODE_URL + "?" + urlencode({"name": name, "count": 1})))
        results = body.get("results")
        if not isinstance(results, list) or not results or not isinstance(results[0], dict):
            raise WeatherError("provider_error")
        return _finite(results[0].get("latitude")), _finite(results[0].get("longitude"))
    except WeatherError:
        raise WeatherError("provider_error") from None
    except Exception:  # noqa: BLE001 - the fetch or the JSON may fail in any way; its text is never kept
        raise WeatherError("provider_error") from None


class OpenMeteoProvider:
    """Open-Meteo: no key (the saved key is never sent). The saved location is geocoded once and its coordinates are cached in the
    data folder; the forecast then gives the current temperature and weather code. Every failure is the same WeatherError with no text
    from the provider, the location or the key."""

    def __init__(self, fetch: Fetch, cache_path: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._fetch, self._cache, self._now = fetch, cache_path, now

    def current(self, location: str, key: str) -> WeatherReading:
        try:
            latitude, longitude = self._coordinates(location)
            body = json.loads(
                self._get(FORECAST_URL + "?" + urlencode({"latitude": latitude, "longitude": longitude, "current": "temperature_2m,weather_code"}))
            )
            current = body["current"]
            code = current["weather_code"]
            if isinstance(code, bool) or not isinstance(code, int):
                raise WeatherError("provider_error")
            temperature = _finite(current["temperature_2m"])
            observed = self._now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return WeatherReading(temperature, condition_for_code(code), observed)
        except WeatherError:
            raise WeatherError("provider_error") from None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):  # network, JSON, or a missing field: never carry the text
            raise WeatherError("provider_error") from None

    def forecast(self, location: str) -> tuple[WeatherReading, list[dict[str, Any]]]:
        """The current weather and the next days in one request. The same place, the same service and the same closed failure as `current`."""
        try:
            latitude, longitude = self._coordinates(location)
            asked = {
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max," + ",".join(EXTRAS.values()),
                "timezone": "auto",
                "forecast_days": FORECAST_DAYS,
            }
            body = json.loads(self._get(FORECAST_URL + "?" + urlencode(asked)))
            now, daily = body["current"], body["daily"]
            observed = self._now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            reading = WeatherReading(_finite(now["temperature_2m"]), condition_for_code(now["weather_code"]), observed)
            columns = zip(
                daily["time"],
                daily["weather_code"],
                daily["temperature_2m_min"],
                daily["temperature_2m_max"],
                daily["precipitation_probability_max"],
                strict=True,
            )
            days = [
                {"day": day, "condition": condition_for_code(code), "low_c": low, "high_c": high, "rain_percent": rain}
                for day, code, low, high, rain in columns
            ]
            for name, column in EXTRAS.items():
                for day, value in zip(days, daily.get(column) or [], strict=False):
                    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
                        day[name] = float(value)
            return reading, days
        except (WeatherError, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise WeatherError("provider_error") from None

    def _get(self, url: str) -> bytes:
        try:
            return self._fetch(url)
        except WeatherError:
            raise
        except Exception:  # noqa: BLE001 - the injected fetch may raise anything; its text is never kept
            raise WeatherError("provider_error") from None

    def _coordinates(self, location: str) -> tuple[float, float]:
        """The area of the saved town, to a tenth of a degree (about 10 km): the forecast needs no more, so nothing finer is ever sent."""
        found = self._read_cache(location)
        if found is None:
            found = geocode(location, self._get)
            self._write_cache(location, *found)
        return round(found[0], 1), round(found[1], 1)

    def _read_cache(self, location: str) -> tuple[float, float] | None:
        try:
            value = json.loads(self._cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(value, dict) or value.get("location") != location:
            return None
        try:
            return _finite(value.get("latitude")), _finite(value.get("longitude"))
        except WeatherError:
            return None

    def _write_cache(self, location: str, latitude: float, longitude: float) -> None:
        temporary = self._cache.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps({"location": location, "latitude": latitude, "longitude": longitude}), encoding="utf-8")
            os.replace(temporary, self._cache)
        except OSError:
            pass  # the coordinates are still used for this answer; the next answer geocodes again
