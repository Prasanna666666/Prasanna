"""Visual owner trip workspace over existing reversible local record actions."""

from __future__ import annotations

import json
import secrets
from html import escape
from itertools import pairwise
from math import cos, radians
from typing import Any

from atlas_core.travel_itinerary import (
    DEFAULT_SPEED,
    MAX_TITLE,
    conflicts,
    distance_km,
    instant,
    moved,
    placed_after,
    placed_after_previous,
    validate_wire,
)

MAP_WIDTH, MAP_HEIGHT, MAP_EDGE = 640, 320, 28
ALERTS = {"overlap": "overlap", "transfer_buffer": "transfer buffer", "too_far": "too far apart for the time between them, even in a straight line"}
# Drag one stop onto another to put it right after that stop: the same reviewed form as the button, so a keyboard does the same.
DRAG_SCRIPT = (
    "<script>(function(){var held=null;document.querySelectorAll('article[data-stop]').forEach(function(a){"
    "a.addEventListener('dragstart',function(e){held=a.dataset.stop;e.dataTransfer.setData('text/plain',held)});"
    "a.addEventListener('dragover',function(e){if(held&&held!==a.dataset.stop)e.preventDefault()});"
    "a.addEventListener('drop',function(e){e.preventDefault();var f=document.querySelector('form[data-reorder=\"'+held+'\"]');"
    "if(!f||held===a.dataset.stop)return;f.elements.after.value=a.dataset.stop;f.requestSubmit(f.querySelector('button'))})})})();</script>"
)

CREATE = "/travel/new"
EDIT = "/travel/itinerary"
POSTS = frozenset({CREATE, EDIT})
NONCE_LENGTH = 32


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _input(name: str, label: str, value: str = "", *, required: bool = True) -> str:
    return f"<label>{_e(label)} <input name='{name}' value='{_e(value)}'{' required' if required else ''}></label>"


def new_trip_form() -> str:
    """Render the form for planning a new trip."""
    return (
        "<details class='card'><summary>Plan a new trip</summary><form method='post' action='/travel/new'>"
        + _input("title", "Trip name")
        + _input("starts", "Start with offset (e.g. 2027-01-03T10:00+01:00)")
        + _input("ends", "End with offset")
        + "<button type='submit'>Create local trip</button></form></details>"
    )


def _hidden(trip: dict[str, Any], row: dict[str, Any] | None = None) -> str:
    fields = {"trip": trip["id"], "version": trip["version"], "entry": row["id"] if row else "", "nonce": secrets.token_hex(16)}
    return "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())


def _booking_select(row: dict[str, Any], bookings: list[dict[str, Any]]) -> str:
    current = row.get("evidence_id")
    options = "<option value=''>No booking document</option>"
    if current:
        options += f"<option value='keep' selected>Keep: {_e(row['evidence_name'])}</option>"
    options += "".join(f"<option value='{_e(b['source_id'])}'>{_e(b['name'])}</option>" for b in bookings if b["source_id"] != current)
    return f"<label>Booking document <select name='evidence'>{options}</select></label>"


def _entry_form(trip: dict[str, Any], row: dict[str, Any] | None = None, bookings: list[dict[str, Any]] | None = None) -> str:
    data = row or {}
    fields = "".join(
        _input(name, label, str(data.get(name, "")))
        for name, label in (("title", "Activity"), ("place", "Place / address"), ("starts", "Starts (with offset)"), ("ends", "Ends (with offset)"))
    )
    source = _input("source", "Source label from your quote (optional, text only)", str(data.get("source", "")), required=False)
    buffer = f"<label>Assumed travel buffer before this stop, minutes <input name='buffer_minutes' type='number' min='0' max='360' value='{_e(data.get('buffer_minutes', 0))}' required></label>"
    place = "".join(
        f"<label>{label} <input name='{name}' inputmode='decimal' value='{_e(data.get(name, ''))}'></label>"
        for name, label in (("lat", "Latitude for the map (optional)"), ("lon", "Longitude (optional)"))
    ) + (
        f"<label>Assumed speed to reach this stop, km/h <input name='speed_kmh' type='number' min='1' max='900' "
        f"value='{_e(data.get('speed_kmh', DEFAULT_SPEED))}'></label>"
    )
    return (
        f"<form method='post' action='{EDIT}'>"
        + _hidden(trip, row)
        + fields
        + source
        + buffer
        + place
        + _booking_select(data, bookings or [])
        + "<button name='operation' value='save'>Save stop</button>"
        + ("<button name='operation' value='remove' formnovalidate>Remove stop</button>" if row else "")
        + "</form>"
    )


def _move_form(trip: dict[str, Any], row: dict[str, Any], operation: str, label: str, minutes: int = 0) -> str:
    extra = f"<input type='hidden' name='minutes' value='{minutes}'>" if operation == "shift" else ""
    return (
        f"<form method='post' action='{EDIT}' class='inline'>{_hidden(trip, row)}{extra}"
        f"<button name='operation' value='{operation}'>{_e(label)}</button></form>"
    )


def entries(trip: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the validated itinerary entries saved on a trip."""
    fields = trip.get("fields") or {}
    return validate_wire(fields.get("itinerary_plan", "[]"), fields["starts"], fields.get("ends", ""))


def _reorder_form(trip: dict[str, Any], row: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    others = "".join(f"<option value='{_e(o['id'])}'>{_e(o['title'])}</option>" for o in rows if o["id"] != row["id"])
    if not others:
        return ""
    return (
        f"<form method='post' action='{EDIT}' class='inline' data-reorder='{_e(row['id'])}'>{_hidden(trip, row)}"
        f"<label>Put after <select name='after'>{others}</select></label><button name='operation' value='after'>Move there</button></form>"
    )


def map_svg(rows: list[dict[str, Any]]) -> str:
    """The stops that have coordinates, drawn to scale from those coordinates alone: no map tiles, no route, nothing fetched."""
    placed = [row for row in rows if "lat" in row]
    if not placed:
        return "<p>No stop has coordinates yet, so there is no map. Add latitude and longitude to a stop.</p>"
    lats, lons = [r["lat"] for r in placed], [r["lon"] for r in placed]
    squeeze = max(0.1, cos(radians((max(lats) + min(lats)) / 2)))
    wide, high = (max(lons) - min(lons)) * squeeze, max(lats) - min(lats)
    fits = [(size - 2 * MAP_EDGE) / spread for size, spread in ((MAP_WIDTH, wide), (MAP_HEIGHT, high)) if spread]
    scale = min(fits, default=0.0)

    def point(row: dict[str, Any]) -> tuple[float, float]:
        x = MAP_WIDTH / 2 + (row["lon"] - (max(lons) + min(lons)) / 2) * squeeze * scale
        y = MAP_HEIGHT / 2 - (row["lat"] - (max(lats) + min(lats)) / 2) * scale
        return round(x, 1), round(y, 1)

    legs, lines = [], []
    for first, second in pairwise(placed):
        (x1, y1), (x2, y2) = point(first), point(second)
        lines.append(f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' stroke='currentColor' stroke-dasharray='5 4'/>")
        legs.append(f"<li>{_e(first['title'])} to {_e(second['title'])}: {distance_km(first, second):.1f} km in a straight line</li>")
    marks = "".join(
        f"<circle cx='{point(r)[0]}' cy='{point(r)[1]}' r='11' fill='currentColor'/>"
        f"<text x='{point(r)[0]}' y='{point(r)[1] + 4}' text-anchor='middle' font-size='12' style='fill:Canvas'>{number}</text>"
        for number, r in enumerate(placed, 1)
    )
    names = "".join(f"<li>{_e(r['title'])}, {_e(r['place'])}</li>" for r in placed)
    return (
        f"<figure class='card'><svg viewBox='0 0 {MAP_WIDTH} {MAP_HEIGHT}' width='100%' role='img' aria-label='Map of {len(placed)} trip stops in time order'>"
        f"{''.join(lines)}{marks}</svg><figcaption>North is up. Drawn from your coordinates; dashed lines are straight, not routes.</figcaption>"
        f"<ol>{names}</ol><ul>{''.join(legs)}</ul></figure>"
    )


def _evidence(row: dict[str, Any], bookings: list[dict[str, Any]] | None) -> str:
    if not row.get("evidence_id"):
        return ""
    name = _e(row["evidence_name"])
    found = next(
        (b for b in bookings or [] if b["source_id"] == row["evidence_id"] and b["version"] == row["evidence_version"]),
        None,
    )
    if found is None:
        return f"<p>Booking document: {name}. It has changed or cannot be read now, so its lines are not shown.</p>"
    lines = "".join(f"<li>Line {_e(line['number'])}: {_e(line['text'])}</li>" for line in found["lines"])
    return f"<details><summary>Booking document: {name}</summary><ul>{lines}</ul></details>"


def panel(trip: dict[str, Any], bookings: list[dict[str, Any]] | None = None) -> str:
    """Render the trip plan panel for a trip and its optional bookings."""
    if not isinstance(trip.get("id"), str) or type(trip.get("version")) is not int or trip["version"] < 1:
        return "<section class='card'><h3>Trip plan unavailable</h3><p>No saved trip revision was returned.</p></section>"
    try:
        rows = entries(trip)
    except (ValueError, KeyError, TypeError):
        return "<section class='card'><h3>Trip plan unavailable</h3><p>Stored dates or itinerary need correction before editing.</p></section>"
    alerts = conflicts(rows)
    titles = {row["id"]: row["title"] for row in rows}
    byid = {row["id"]: row for row in rows}
    warnings = "".join(
        f"<li>{_e(titles[alert['first']])} and {_e(titles[alert['second']])}: {_e(ALERTS[alert['kind']])}"
        + _move_form(trip, byid[alert["second"]], "settle", "Move after " + titles[alert["first"]])
        + "</li>"
        for alert in alerts
    )
    days: dict[str, list[str]] = {}
    for row in rows:
        day = row["starts"][:10]
        block = (
            f"<article class='card' draggable='true' data-stop='{_e(row['id'])}'><small>{_e(row['starts'][11:])} → {_e(row['ends'])}</small><h3>{_e(row['title'])}</h3>"
            f"<p>{_e(row['place'])} · {row['buffer_minutes']} min transfer assumption"
            + (f" · source: {_e(row['source'])}" if row.get("source") else "")
            + "</p>"
            + _evidence(row, bookings)
            + _move_form(trip, row, "shift", "Move 15 min earlier", -15)
            + _move_form(trip, row, "shift", "Move 15 min later", 15)
            + _reorder_form(trip, row, rows)
            + f"<details><summary>Edit stop</summary>{_entry_form(trip, row, bookings)}</details></article>"
        )
        days.setdefault(day, []).append(block)
    listing = "".join(f"<section><h3>{_e(day)}</h3><div class='panels'>{''.join(blocks)}</div></section>" for day, blocks in days.items())
    return (
        "<section><h2>Editable trip plan</h2><p>Stops are ordered by exact time, and edits stay on this trip. Travel buffers and speeds are your assumptions; no map route or live travel time has been checked.</p>"
        + map_svg(rows)
        + (
            f"<p role='alert'>{len(alerts)} scheduling conflicts</p><ul>{warnings}</ul>"
            if alerts
            else "<p>No overlaps or short assumed buffers among recorded stops.</p>"
        )
        + (listing or "<p>No trip stops recorded yet.</p>")
        + f"<details class='card'><summary>Add a stop</summary>{_entry_form(trip, None, bookings)}</details></section>"
        + DRAG_SCRIPT
    )


def create(link: Any, form: dict[str, str]) -> tuple[str, str]:
    """Create a trip from the form and return two strings: the outcome and a notice."""
    try:
        title, starts, ends = (form[name].strip() for name in ("title", "starts", "ends"))
        if not title or len(title) > MAX_TITLE or not title.isprintable() or instant(ends) <= instant(starts):
            raise ValueError("bad trip")
    except (ValueError, KeyError):
        return "", "Trip not created: enter a title, start and end with offsets."
    token = secrets.token_hex(16)
    trip_id = "trip-" + token
    result = link.travel_create(
        {"id": trip_id, "title": title, "date": starts, "fields": {"starts": starts, "ends": ends, "journey_status": "planned"}}, "travel-new-" + token
    )
    if not result or result.get("status") != "done":
        return "", "Atlas did not create this trip."
    return trip_id, "Trip created locally. Nothing was booked."


def _extras(form: dict[str, str], old: dict[str, Any] | None, bookings: list[dict[str, Any]]) -> dict[str, Any]:
    """The optional coordinates and booking document of a saved stop. A chosen document must be one the Core just read as a booking."""
    extra: dict[str, Any] = {}
    lat, lon = form.get("lat", "").strip(), form.get("lon", "").strip()
    if lat or lon:
        extra = {"lat": float(lat), "lon": float(lon), "speed_kmh": int(form.get("speed_kmh", "") or DEFAULT_SPEED)}
    chosen = form.get("evidence", "")
    if chosen == "keep" and old and old.get("evidence_id"):
        extra |= {name: old[name] for name in ("evidence_id", "evidence_version", "evidence_name")}
    elif chosen:
        paper = next((b for b in bookings if b["source_id"] == chosen), None)
        if paper is None:
            raise ValueError("no such booking document")
        extra |= {"evidence_id": paper["source_id"], "evidence_version": paper["version"], "evidence_name": paper["name"]}
    return extra


def edit(  # noqa: PLR0912 - one branch per owner operation
    link: Any, trip: dict[str, Any], form: dict[str, str], bookings: list[dict[str, Any]] | None = None
) -> str:
    """Apply an owner edit to a trip, refusing if the trip version has changed, and return a notice."""
    if str(trip.get("version")) != form.get("version"):
        return "Trip changed; open it again. Nothing changed."
    try:
        rows = entries(trip)
        ident = form.get("entry", "")
        old = next((row for row in rows if row["id"] == ident), None)
        if ident and old is None:
            raise ValueError("no such stop")
        if form.get("operation") in ("shift", "settle", "after") and old is None:
            raise ValueError("no such stop")
        if form.get("operation") == "remove" and old is not None:
            rows.remove(old)
        elif form.get("operation") == "shift":
            rows = moved(rows, ident, int(form.get("minutes", "x")))
        elif form.get("operation") == "settle":
            rows = placed_after_previous(rows, ident)
        elif form.get("operation") == "after":
            rows = placed_after(rows, ident, form.get("after", ""))
        elif form.get("operation") == "save":
            if old:
                rows.remove(old)
            entry = {
                "id": ident or secrets.token_hex(12),
                "title": form["title"],
                "place": form["place"],
                "starts": form["starts"],
                "ends": form["ends"],
                "buffer_minutes": int(form["buffer_minutes"]),
            }
            if form.get("source", "").strip():  # SCR-05: a label only; no link is stored or fetched
                entry["source"] = form["source"].strip()
            entry |= _extras(form, old, bookings or [])
            rows.append(entry)
        else:
            raise ValueError("invalid operation")
        fields = trip["fields"]
        wire = json.dumps(
            validate_wire(json.dumps(rows, ensure_ascii=False), fields["starts"], fields.get("ends", "")), ensure_ascii=False, separators=(",", ":")
        )
        nonce = form.get("nonce", "")
        if len(nonce) != NONCE_LENGTH or not nonce.isalnum():
            raise ValueError("invalid edit")
    except (ValueError, KeyError, TypeError):
        return "Stop not changed: enter valid offset times inside the trip and a transfer buffer."
    value = link.travel_edit({"id": trip["id"], "expected_version": trip["version"], "fields": {"itinerary_plan": wire}}, "travel-stop-" + nonce)
    return "Trip stop saved. Undo from Actions." if value and value.get("status") == "done" else "Trip changed or Atlas refused the edit; nothing was saved."
