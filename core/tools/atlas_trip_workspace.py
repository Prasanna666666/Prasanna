"""Visual owner trip workspace over existing reversible local record actions."""

from __future__ import annotations

import json
import secrets
from html import escape
from typing import Any

from atlas_core.travel_itinerary import MAX_TITLE, conflicts, instant, moved, placed_after_previous, validate_wire

CREATE = "/travel/new"
EDIT = "/travel/itinerary"
POSTS = frozenset({CREATE, EDIT})
NONCE_LENGTH = 32


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _input(name: str, label: str, value: str = "", *, required: bool = True) -> str:
    return f"<label>{_e(label)} <input name='{name}' value='{_e(value)}'{' required' if required else ''}></label>"


def new_trip_form() -> str:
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


def _entry_form(trip: dict[str, Any], row: dict[str, Any] | None = None) -> str:
    data = row or {}
    fields = "".join(
        _input(name, label, str(data.get(name, "")))
        for name, label in (("title", "Activity"), ("place", "Place / address"), ("starts", "Starts (with offset)"), ("ends", "Ends (with offset)"))
    )
    source = _input("source", "Source label from your quote (optional, text only)", str(data.get("source", "")), required=False)
    buffer = f"<label>Assumed travel buffer before this stop, minutes <input name='buffer_minutes' type='number' min='0' max='360' value='{_e(data.get('buffer_minutes', 0))}' required></label>"
    return (
        f"<form method='post' action='{EDIT}'>"
        + _hidden(trip, row)
        + fields
        + source
        + buffer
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
    fields = trip.get("fields") or {}
    return validate_wire(fields.get("itinerary_plan", "[]"), fields["starts"], fields.get("ends", ""))


def panel(trip: dict[str, Any]) -> str:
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
        f"<li>{_e(titles[alert['first']])} and {_e(titles[alert['second']])}: {_e(alert['kind'].replace('_', ' '))}"
        + _move_form(trip, byid[alert["second"]], "settle", "Move after " + titles[alert["first"]])
        + "</li>"
        for alert in alerts
    )
    days: dict[str, list[str]] = {}
    for row in rows:
        day = row["starts"][:10]
        block = (
            f"<article class='card'><small>{_e(row['starts'][11:])} → {_e(row['ends'])}</small><h3>{_e(row['title'])}</h3>"
            f"<p>{_e(row['place'])} · {row['buffer_minutes']} min transfer assumption"
            + (f" · source: {_e(row['source'])}" if row.get("source") else "")
            + "</p>"
            + _move_form(trip, row, "shift", "Move 15 min earlier", -15)
            + _move_form(trip, row, "shift", "Move 15 min later", 15)
            + f"<details><summary>Edit stop</summary>{_entry_form(trip, row)}</details></article>"
        )
        days.setdefault(day, []).append(block)
    listing = "".join(f"<section><h3>{_e(day)}</h3><div class='panels'>{''.join(blocks)}</div></section>" for day, blocks in days.items())
    return (
        "<section><h2>Editable trip plan</h2><p>Stops are ordered by exact time, and edits stay on this trip. Travel buffers are your assumptions; no map route or live travel time has been checked.</p>"
        + (
            f"<p role='alert'>{len(alerts)} scheduling conflicts</p><ul>{warnings}</ul>"
            if alerts
            else "<p>No overlaps or short assumed buffers among recorded stops.</p>"
        )
        + (listing or "<p>No trip stops recorded yet.</p>")
        + f"<details class='card'><summary>Add a stop</summary>{_entry_form(trip)}</details></section>"
    )


def create(link: Any, form: dict[str, str]) -> tuple[str, str]:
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


def edit(link: Any, trip: dict[str, Any], form: dict[str, str]) -> str:
    if str(trip.get("version")) != form.get("version"):
        return "Trip changed; open it again. Nothing changed."
    try:
        rows = entries(trip)
        ident = form.get("entry", "")
        old = next((row for row in rows if row["id"] == ident), None)
        if ident and old is None:
            raise ValueError("no such stop")
        if form.get("operation") in ("shift", "settle") and old is None:
            raise ValueError("no such stop")
        if form.get("operation") == "remove" and old is not None:
            rows.remove(old)
        elif form.get("operation") == "shift":
            rows = moved(rows, ident, int(form.get("minutes", "x")))
        elif form.get("operation") == "settle":
            rows = placed_after_previous(rows, ident)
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
