"""Weather at a trip's destination: one provider reading per upcoming trip, every number computed here.

A trip gets a fact only when it is planned, has a destination name and a start date that is today or later. The provider receives the
destination name (it geocodes the name itself); the owner's saved city stays the home weather and is never used here. With no provider, no
saved provider key, a provider error or an implausible reading, the trip gets no fact and no text. The local model never sees a number it
did not get from here: insights.apply_wording keeps the computed wording unless the model's reply invents no number.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from .weather import CONDITIONS, WeatherReading, WeatherProvider, load_settings

MAX_DESTINATION = 80
MAX_TRIPS = 20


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
    return text if 2 <= len(text) <= MAX_DESTINATION and text.isprintable() else None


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
        and -90.0 <= reading.temperature_c <= 60.0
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
        except Exception:  # the provider's text may carry the key or the place: it is dropped, and so is this trip's fact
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
