"""Weather at a trip's destination: one provider reading per upcoming trip, every number computed here.

A trip gets a fact only when it is planned, has a destination name and a start date that is today or later. The provider receives the
destination name (it geocodes the name itself); the owner's saved city stays the home weather and is never used here. With no provider, no
saved provider key, a provider error or an implausible reading, the trip gets no fact and no text. The local model never sees a number it
did not get from here: insights.apply_wording keeps the computed wording unless the model's reply invents no number.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from .weather import COLDEST_C, CONDITIONS, HOTTEST_C, Fetch, WeatherError, WeatherProvider, WeatherReading, geocode, load_settings

MIN_DESTINATION, MAX_DESTINATION = 2, 80
MAX_TRIPS = 20
PLACES_FILE = "trip_places.json"  # under the data folder: {destination name: {"latitude": .., "longitude": ..}}, geocoded once per name
MAX_PLACES = 200  # the cache is small; a destination past this count is geocoded for its answer and not kept
MAX_PIN_TITLE = 60  # the map item's title limit (contract)
MAX_PIN_DETAIL = 120  # the map item's detail limit (contract)


def _day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _destination(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if MIN_DESTINATION <= len(text) <= MAX_DESTINATION and text.isprintable() else None


def upcoming(rows: Sequence[Mapping[str, Any]], today: date) -> list[tuple[Mapping[str, Any], str, date]]:
    """Planned trips with a destination and a date today or later, nearest first. Rows are raw record fields, checked here."""
    found = []
    for row in rows:
        destination, day = _destination(row.get("destination")), _day(row.get("starts"))
        if destination is None or day is None or day < today or row.get("journey_status", "planned") != "planned":
            continue
        found.append((row, destination, day))
    return sorted(found, key=lambda item: (item[2], str(item[0].get("id"))))[:MAX_TRIPS]


def _reading_ok(reading: object) -> bool:
    return (
        isinstance(reading, WeatherReading)
        and isinstance(reading.temperature_c, float)
        and math.isfinite(reading.temperature_c)
        and COLDEST_C <= reading.temperature_c <= HOTTEST_C
        and reading.condition in CONDITIONS
    )


def weather_facts(rows: Sequence[Mapping[str, Any]], provider: WeatherProvider | None, settings_path: Path, today: date) -> list[dict[str, Any]]:
    """One fact per upcoming trip the provider answers for. A provider error is dropped without its text, and so is the trip."""
    if provider is None:
        return []
    settings = load_settings(settings_path)
    if settings is None:
        return []
    facts = []
    for row, destination, day in upcoming(rows, today):
        try:
            reading = provider.current(destination, settings.key)
        except Exception:  # noqa: BLE001, S112 # nosec B112 - the provider's text may carry the key or the place: it is dropped, and so is this trip's fact
            continue
        if not _reading_ok(reading):
            continue
        facts.append(
            {
                "trip": str(row["id"]),
                "title": str(row.get("title", "")),
                "destination": destination,
                "days_until": (day - today).days,
                "temperature_c": reading.temperature_c,
                "condition": reading.condition,
            }
        )
    return facts


def temperature_text(fact: Mapping[str, Any]) -> str:
    return f"{fact['temperature_c']:.1f} C"  # no degree sign: a card value must match the contract pattern


def days_text(fact: Mapping[str, Any]) -> str:
    days = int(fact["days_until"])
    return "today" if days == 0 else f"{days} day{'' if days == 1 else 's'} to go"


def card_detail(fact: Mapping[str, Any]) -> str:
    """The travel card's detail: the condition at the destination and the days until the trip."""
    return f"{str(fact['condition']).capitalize()} in {fact['destination']} · {days_text(fact)}"


def item_text(fact: Mapping[str, Any]) -> str:
    """The fact on one trip item of the Travel page."""
    return f"Weather at destination: {temperature_text(fact)}, {fact['condition']} · {days_text(fact)}"


def _planned_with_destination(rows: Sequence[Mapping[str, Any]]) -> list[tuple[Mapping[str, Any], str]]:
    """Every planned trip with a destination name, dated trips first by date, undated last; capped at MAX_TRIPS."""
    found = []
    for row in rows:
        destination = _destination(row.get("destination"))
        if destination is None or row.get("journey_status", "planned") != "planned":
            continue
        found.append((row, destination))

    def order(item: tuple[Mapping[str, Any], str]) -> tuple[bool, date, str]:
        day = _day(item[0].get("starts"))
        return (day is None, day or date.max, str(item[0].get("id")))

    return sorted(found, key=order)[:MAX_TRIPS]


def _read_places(path: Path) -> dict[str, tuple[float, float]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    places = {}
    for name, coords in value.items():
        if isinstance(name, str) and isinstance(coords, dict):
            lat, lon = coords.get("latitude"), coords.get("longitude")
            if isinstance(lat, float) and isinstance(lon, float) and math.isfinite(lat) and math.isfinite(lon):
                places[name] = (lat, lon)
    return places


def _write_places(path: Path, places: Mapping[str, tuple[float, float]]) -> None:
    temporary = path.with_suffix(".tmp")
    value = {name: {"latitude": lat, "longitude": lon} for name, (lat, lon) in places.items()}
    try:
        temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass  # the pins are still returned for this answer; the next answer geocodes again


def _pin_detail(row: Mapping[str, Any], fact: Mapping[str, Any] | None) -> str:
    """Short detail for a pin: the trip's start date, then the weather line when a fact exists. Computed here, never by the model."""
    parts = []
    day = _day(row.get("starts"))
    parts.append(day.isoformat() if day is not None else "no date")
    if fact is not None:
        parts.append(f"{temperature_text(fact)}, {fact['condition']}")
    return " · ".join(parts)[:MAX_PIN_DETAIL]


def map_pins(
    rows: Sequence[Mapping[str, Any]],
    facts: Sequence[Mapping[str, Any]],
    fetch: Fetch,
    places_path: Path,
) -> list[dict[str, Any]]:
    """One map pin per planned trip with a destination whose name geocodes. The destination name is geocoded once and cached under the data
    folder; a failed geocode omits the pin and is not cached, so no coordinates are ever invented. Only the destination name is sent to the
    provider (through the injected fetch). `facts` are the trip weather facts, used only for the detail line."""
    places = _read_places(places_path)
    by_trip = {str(fact["trip"]): fact for fact in facts}
    pins, changed = [], False
    for row, destination in _planned_with_destination(rows):
        coords = places.get(destination)
        if coords is None:
            try:
                coords = geocode(destination, fetch)
            except WeatherError:
                continue  # no pin for this trip: the coordinates are not known
            if len(places) < MAX_PLACES:
                places[destination] = coords
                changed = True
        title = str(row.get("title") or destination)[:MAX_PIN_TITLE]
        pins.append(
            {
                "id": str(row["id"]),
                "title": title,
                "latitude": coords[0],
                "longitude": coords[1],
                "detail": _pin_detail(row, by_trip.get(str(row["id"]))),
            }
        )
    if changed:
        _write_places(places_path, places)
    return pins
