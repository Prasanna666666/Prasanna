"""Owner weather: a read-only provider interface behind GET /v1/weather.

Atlas never invents weather. With no provider wired in, or with no owner location or provider key saved, the answer is the closed
status `not_configured` and carries no numbers. The owner's location and provider key are read from one owner config file under the
data folder (`weather.json`, owner-readable only). Neither value is returned, logged or put in an error message. This module makes no
network call itself: a live provider is an outside input (the owner's chosen provider and location) and is not part of this change.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

NOT_CONFIGURED, OK, PROVIDER_ERROR = "not_configured", "ok", "provider_error"
STATUSES = (NOT_CONFIGURED, OK, PROVIDER_ERROR)  # closed: the route answers one of these and nothing else
CONDITIONS = ("clear", "cloudy", "rain", "snow", "fog", "storm", "other")  # closed categories: a provider text is never returned
CONFIG_FILE = "weather.json"  # under the data folder: {"location": "...", "provider_key": "..."}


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
    location, key = value.get("location"), value.get("provider_key")
    if not isinstance(location, str) or not 2 <= len(location.strip()) <= 80:
        return None
    if not isinstance(key, str) or not key.strip() or len(key) > 256:
        return None
    return WeatherSettings(location.strip(), key.strip())


def _reading_ok(reading: WeatherReading) -> bool:
    return (
        isinstance(reading, WeatherReading)
        and isinstance(reading.temperature_c, float)
        and math.isfinite(reading.temperature_c)
        and -90.0 <= reading.temperature_c <= 60.0
        and reading.condition in CONDITIONS
        and isinstance(reading.observed_at, str)
        and 0 < len(reading.observed_at) <= 40
    )


class WeatherService:
    """Answers GET /v1/weather. Without a provider, or without saved settings, nothing is read and nothing is invented."""

    def __init__(self, settings_path: Path, provider: WeatherProvider | None = None) -> None:
        self._path, self._provider = settings_path, provider

    def status(self) -> dict[str, Any]:
        settings = load_settings(self._path)
        if self._provider is None or settings is None:
            return {"status": NOT_CONFIGURED}
        try:
            reading = self._provider.current(settings.location, settings.key)
        except Exception:  # any provider failure is the same closed answer; its text may hold the key, so it is dropped
            return {"status": PROVIDER_ERROR}
        if not _reading_ok(reading):
            return {"status": PROVIDER_ERROR}
        return {
            "status": OK,
            "temperature_c": reading.temperature_c,
            "condition": reading.condition,
            "observed_at": reading.observed_at,
        }
