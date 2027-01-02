"""The day at a glance for the Today page: the weather, today's and tomorrow's schedule, what is due, and what is coming up (TDY, PAGE-01).

Every line is one of the owner's own records or the weather provider's reading; dates are compared by code in the owner's local time, and a record
without a usable date is left out, never guessed. Only the saved place reaches the weather provider (weather.py)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, tzinfo
from typing import Any

SCHEDULE_DAYS = 1  # today and tomorrow
DUE_DAYS = 7
OVERDUE_DAYS = 30
SOON_DAYS = 30
SHOWN = 6  # rows of one list: the page is a glance, the records view holds the rest
LABEL, VALUE = 60, 60  # the contract's bounds
WEATHER, WEAR, SCHEDULE, TODO, SOON = "Weather", "What to wear", "Your day", "To do", "Coming up"
MEALS = ("breakfast", "lunch", "dinner")
_DUE = {
    "admin": (("due_on", ""),),
    "projects": (("due_on", ""),),
    "commitments": (("due_on", ""),),
    "read": (("due_on", ""),),  # found by the local model in a mail or document
    "inventory": (("return_by", "Return"), ("maintenance_due", "Maintenance"), ("repair_due", "Repair")),
}
_LATER = {"read_later": (("due_on", ""),), "admin": (("renewal_on", "Renews"),), "inventory": (("warranty_until", "Warranty ends"),)}


def _moment(value: object, zone: tzinfo | None) -> tuple[date, str] | None:
    """A stored date or time as the owner's local day and clock time; the time is empty for a whole day."""
    text = str(value or "").strip()
    try:
        if len(text) == len("2026-12-28"):
            return date.fromisoformat(text), ""
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    local = (when if when.tzinfo else when.replace(tzinfo=UTC)).astimezone(zone)
    return local.date(), f"{local:%H:%M}"


def away(days: int) -> str:
    """A number of days in words."""
    if days < 0:
        return "1 day late" if days == -1 else f"{-days} days late"
    return {0: "Today", 1: "Tomorrow"}.get(days, f"In {days} days")


def _row(label: object, value: str) -> dict[str, str]:
    text = " ".join(str(label or "").split())
    return {"label": text if len(text) <= LABEL else text[: LABEL - 1].rstrip() + "…", "value": value[:VALUE]}


def schedule(records: Iterable[tuple[str, str, Mapping[str, Any]]], meals: Mapping[str, Any], today: date, zone: tzinfo | None) -> list[dict[str, str]]:
    """Today's and tomorrow's events and trips in time order, and the meals planned for today. `records`: (domain, title, fields)."""
    found = []
    for domain, title, fields in records:
        at = _moment(fields.get("starts"), zone) if domain in ("calendar", "travel") else None
        if at is None or not 0 <= (at[0] - today).days <= SCHEDULE_DAYS or fields.get("journey_status") in ("visited", "not_taken"):
            continue
        found.append(((at[0] - today).days, at[1], _row(title, f"{away((at[0] - today).days)} {at[1]}".strip())))
    rows = [row for _, _, row in sorted(found, key=lambda item: item[:2])]
    planned = [_row(meal["recipe"], slot.capitalize()) for slot in MEALS if (meal := meals.get(f"{today}:{slot}")) and not meal.get("eaten")]
    return rows + planned


def _dated(
    records: Iterable[tuple[str, str, Mapping[str, Any]]], wanted: Mapping[str, Any], today: date, first: int, last: int
) -> list[tuple[int, dict[str, str]]]:
    found = []
    for domain, title, fields in records:
        if domain in ("admin", "projects", "commitments") and fields.get("status") not in (None, "open"):
            continue
        if domain == "inventory" and fields.get("ownership_status") in ("returned", "sold"):
            continue
        for field, word in wanted.get(domain, ()):
            at = _moment(fields.get(field), None)
            if at is not None and first <= (days := (at[0] - today).days) <= last:
                found.append((days, _row(title, f"{word} {away(days).lower()}".strip() if word else away(days))))
    return found


def due(records: Sequence[tuple[str, str, Mapping[str, Any]]], bills: Iterable[Mapping[str, Any]], today: date) -> list[dict[str, str]]:
    """What needs doing within a week or is late: paperwork, projects, promises, returns and planned bills, soonest first."""
    found = _dated(records, _DUE, today, -OVERDUE_DAYS, DUE_DAYS)
    for bill in bills:
        at = _moment(bill.get("due_date"), None)
        if at is not None and 0 <= (days := (at[0] - today).days) <= DUE_DAYS:
            found.append((days, _row(bill.get("description"), f"{bill['currency']} {bill['amount']} · {away(days)}")))
    return [row for _, row in sorted(found, key=lambda item: item[0])]


def soon(records: Sequence[tuple[str, str, Mapping[str, Any]]], occasions: Iterable[Mapping[str, Any]], today: date) -> list[dict[str, str]]:
    """What is worth knowing ahead: birthdays and other dates of people, renewals and warranties that end, soonest first."""
    found = _dated(records, _LATER, today, 0, SOON_DAYS)
    for item in occasions:
        days = int(item["days_left"])
        if 0 <= days <= SOON_DAYS:
            found.append((days, _row(f"{item['person']} · {item['kind']}", away(days))))
    return [row for _, row in sorted(found, key=lambda item: item[0])]


def _degrees(value: float) -> str:
    return f"{round(value)}°".replace("-0°", "0°")


def weather_rows(weather: Mapping[str, Any]) -> tuple[str, list[dict[str, str]]]:
    """The reading now ("7° cloudy") and one row for each forecast day ("4° to 8°, rain 60%"). Empty when there is no reading."""
    if weather.get("status") != "ok":
        return "", []
    now = f"{_degrees(weather['temperature_c'])} {weather['condition']}"
    rows = [_row("Now", now)]
    for day in weather.get("days") or []:
        rain = f", {day['condition']} {day['rain_percent']}%" if day["rain_percent"] is not None else f", {day['condition']}"
        rows.append(_row(day["day"], f"{_degrees(day['low_c'])} to {_degrees(day['high_c'])}{rain}"))
    return now, rows


RAIN_LIKELY, WINDY_KMH, SUN_STRONG = 40, 35, 3  # percent, km/h, and the UV index from which the WHO advises protection
# What keeps a person comfortable at the coldest the day feels, warmest first: (feels at most, what, extras)
_LAYERS = (
    (-5, "Heavy winter coat", ("Hat", "Gloves", "Scarf")),
    (3, "Winter coat", ("Hat", "Gloves", "Scarf")),
    (8, "Warm jacket", ("Scarf",)),
    (14, "Light jacket", ()),
    (19, "Long sleeves", ()),
    (99, "Light clothes", ()),
)


def wear(weather: Mapping[str, Any]) -> list[dict[str, str]]:
    """What to put on today and why, from today's forecast: the coldest it feels, rain or snow, wind and sun. Nothing without a forecast for today."""
    today = next(iter(weather.get("days") or []), None)
    if weather.get("status") != "ok" or today is None:
        return []
    low, high = min(today.get("feels_low_c", today["low_c"]), weather["temperature_c"]), today["high_c"]
    _, coat, extras = next(layer for layer in _LAYERS if low <= layer[0])
    rows = [_row(coat, f"Feels like {_degrees(low)}")] + [_row(extra, "Cold outside" if extra != "Scarf" else "Keeps the wind out") for extra in extras]
    rain, windy = today["rain_percent"] or 0, (today.get("wind_kmh") or 0) >= WINDY_KMH
    if today["condition"] == "snow":
        rows.append(_row("Boots with grip", "Snow today"))
    elif rain >= RAIN_LIKELY or today["condition"] in ("rain", "storm"):
        rows.append(_row("Rain jacket" if windy else "Umbrella", (f"Rain {rain}%" if rain else "Rain today") + (", windy" if windy else "")))
        rows.append(_row("Waterproof shoes", "Wet streets"))
    if (today.get("uv_index") or 0) >= SUN_STRONG:
        rows.append(_row("Sunglasses and sunscreen", f"UV {round(today['uv_index'])}"))
    if high - low >= 10 and high >= 15:  # noqa: PLR2004  (a cool morning before a warm afternoon)
        rows.append(_row("Layers you can take off", f"Up to {_degrees(high)} later"))
    return rows


def visuals(day: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The day's parts as page visuals. A part with nothing in it is not sent."""
    now, forecast = weather_rows(day.get("weather") or {})
    out = [{"kind": "timeline", "title": WEATHER, "value": now, "items": forecast}] if forecast else []
    if clothes := wear(day.get("weather") or {}):
        out.append({"kind": "carousel", "title": WEAR, "value": clothes[0]["label"], "items": clothes})
    for title, key in ((SCHEDULE, "schedule"), (TODO, "due"), (SOON, "soon")):
        rows = list(day.get(key) or [])
        if rows:
            out.append({"kind": "list", "title": title, "value": str(len(rows)), "items": rows[:SHOWN]})
    return out
