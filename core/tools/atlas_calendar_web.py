"""The website's calendar page (CAL-01, UC-L21): today's and the next six days' agenda, a create form, and a planner that shows
free and busy time.

The owner's own calendar records are read through the Core (`fetch`) and written through the Core's gateway action
`calendar.create` (`act`, owner-signed, never needs approval). The planner and the timezone resolver are the same pure functions the
Core uses (`atlas_core.calendar_plan`, `atlas_core.wall_time`), run here on the records the page has read. Nothing is booked
outside this device, and nothing is saved unless the owner's local time is one exact instant in the chosen zone.

Owner decisions (23 Dec 2026): the zone defaults to Etc/UTC and is always shown; an ambiguous (repeated) local time is never saved
until the owner picks one of its two offsets; a skipped local time is refused, never moved; incomplete or partial calendar data is
never read as free time.
"""

from __future__ import annotations

import html
import secrets
import sys
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.calendar_plan import DURATIONS, MAX_OPTIONS, selection, suggestions
from atlas_core.errors import CoreError
from atlas_core.wall_time import WallTimeError, resolve_wall_time

Fetch = Callable[[str], dict[str, Any] | None]
Act = Callable[[str, dict[str, Any]], dict[str, Any] | None]

ROUTE = "/calendar"
CREATE_PATH = "/calendar/create"
RECORDS_PATH = "/v1/records/calendar"  # the owner's calendar records, first page (the Core's `records` read)
CREATE_ACTION = "calendar.create"  # the Core's gateway action; the local, reversible owner change that never prompts
DEFAULT_ZONE = "Etc/UTC"
MAX_TITLE = 100
DEFAULT_MINUTES = 60
AGENDA_DAYS = 7
REFUSALS = {
    "unavailable_time_zone": "That time zone is not known. Nothing was saved.",
    "invalid_wall_time": "That date or time is not valid. Nothing was saved.",
    "unsupported_year": "That year is outside the supported range. Nothing was saved.",
}
_CHECK_YEAR = "2026-01-01T12:00"


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def new_record_id() -> str:
    """Return a new random identifier for a calendar record."""
    return "cal-" + secrets.token_hex(8)


def _notice(text: str) -> str:
    return f"<p class='notice' role='status'>{_e(text)}</p>" if text else ""


def _zone_name(raw: str | None) -> str | None:
    name = (raw or "").strip() or DEFAULT_ZONE
    try:
        resolve_wall_time(_CHECK_YEAR, name)
    except WallTimeError:
        return None
    return name


def _instant(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        stamp = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None and stamp.utcoffset() is not None else None


def _resolve(local: str, zone: str, choice: str | None) -> tuple[datetime | None, str, list[datetime]]:
    """(the one instant, a refusal, the two offsets the owner must choose between). Never a guessed instant."""
    try:
        found = resolve_wall_time(local, zone)
    except WallTimeError as error:
        return None, REFUSALS.get(str(error), REFUSALS["invalid_wall_time"]), []
    if found.state == "nonexistent":
        return None, f"That local time does not exist in {zone}: the clocks skip it. Choose another time. Nothing was saved.", []
    if found.state == "exact":
        return found.choices[0], "", []
    if choice in ("0", "1"):
        return found.choices[int(choice)], "", []
    return None, "", list(found.choices)


def _offset(stamp: datetime) -> str:
    return stamp.isoformat()[-6:]


def _hm(stamp: datetime, zone: str) -> str:
    return stamp.astimezone(ZoneInfo(zone)).strftime("%H:%M")


def _create_form(values: dict[str, str], zone: str, chooser: str = "") -> str:
    def field(name: str, label: str, kind: str = "text", extra: str = "") -> str:
        return f"<label>{_e(label)}<input name='{_e(name)}' type='{kind}' value='{_e(values.get(name, ''))}' {extra}></label>"

    return (
        "<section class='card'><h2>Add an event</h2>"
        f"<p class='lead'>Times are read in {_e(zone)}. The event is saved to your calendar; nothing is sent to anyone.</p>"
        f"<form method='post' action='{CREATE_PATH}'>"
        + field("title", "Title", extra=f"maxlength='{MAX_TITLE}' required")
        + field("day", "Date", "date", extra="required")
        + field("start", "Start (HH:MM)", extra="required")
        + field("end", "End (HH:MM)", extra="required")
        + field("zone", "Time zone", extra="required")
        + chooser
        + "<button class='btn' type='submit'>Save event</button></form></section>"
    )


def _chooser(name: str, label: str, options: list[datetime], zone: str, hidden: dict[str, str]) -> str:
    rows = "".join(
        f"<label><input type='radio' name='{name}' value='{index}' required> {_e(_hm(stamp, zone))} (UTC{_offset(stamp)})</label>"
        for index, stamp in enumerate(options)
    )
    kept = "".join(f"<input type='hidden' name='{_e(key)}' value='{_e(value)}'>" for key, value in hidden.items())
    return (
        f"<fieldset class='chooser'><legend>{_e(label)} happens twice in {_e(zone)}. Pick the one you mean; nothing is saved until you do."
        f"</legend>{kept}{rows}</fieldset>"
    )


def _events(records: Iterable[dict[str, Any]], zone: str) -> tuple[list[tuple[datetime, datetime | None, str]], int]:
    rows, unreadable = [], 0
    for row in records:
        fields = row.get("fields") if isinstance(row, dict) else None
        starts = _instant((fields or {}).get("starts"))
        if starts is None:
            unreadable += 1
            continue
        rows.append((starts, _instant(fields.get("ends")), str(row.get("title", ""))))
    rows.sort(key=lambda item: item[0])
    return rows, unreadable


def _agenda(fetch: Fetch, now: datetime, zone: str) -> str:
    listing = fetch(RECORDS_PATH)
    if listing is None:
        return "<p class='notice'>The Core did not answer. Nothing is shown as empty; try again once the Core is running.</p>"
    rows, unreadable = _events(listing.get("records", []), zone)
    local = ZoneInfo(zone)
    today = now.astimezone(local).date()
    parts = []
    if listing.get("next_cursor") is not None:
        parts.append("<p class='notice'>Only the first page of your calendar is read here; later events are not in this agenda.</p>")
    if unreadable:
        parts.append(f"<p class='notice'>{unreadable} event(s) have no readable start time and are not shown.</p>")
    for offset in range(AGENDA_DAYS):
        day = today + timedelta(days=offset)
        items = [(s, e, t) for s, e, t in rows if s.astimezone(local).date() == day]
        heading = "Today" if offset == 0 else day.strftime("%A %d %B %Y")
        listed = "".join(
            f"<li class='row'>{_e(s.astimezone(local).strftime('%H:%M'))} to {_e(e.astimezone(local).strftime('%H:%M')) if e else 'no end time'}"
            f" &middot; {_e(title)}</li>"
            for s, e, title in items
        )
        parts.append(f"<section class='card'><h2>{_e(heading)}</h2>" + (f"<ul>{listed}</ul>" if listed else "<p class='empty'>No events.</p>") + "</section>")
    return "".join(parts)


def _planner(query: dict[str, str], fetch: Fetch, now: datetime, zone: str) -> str:  # noqa: PLR0911 - one return per refusal
    day, minutes = query.get("day", ""), query.get("minutes", "")
    start, problem, options = _resolve(f"{day}T{query.get('from', '')}", zone, None)
    stop, problem_end, options_end = _resolve(f"{day}T{query.get('to', '')}", zone, None)
    if problem or problem_end:
        return _notice(problem or problem_end)
    if options or options_end:
        return _notice("That planner time is not one exact time: it happens twice in this zone. Enter an exact time.")
    if not minutes.isdigit() or int(minutes) not in DURATIONS:
        return _notice("Choose a length of 15, 30, 45, 60, 90 or 120 minutes.")
    try:
        window = selection({"starts": start.isoformat(), "ends": stop.isoformat(), "minutes": int(minutes), "apple_calendar": False}, now)
    except CoreError:
        return _notice("That planner window is not valid. Choose a window that starts now or later, within 180 days, at most 7 days long.")
    listing = fetch(RECORDS_PATH)
    if listing is None:
        return _notice("The Core did not answer. No free time is shown; try again once the Core is running.")
    records = listing.get("records", [])
    if listing.get("next_cursor") is not None:
        return _notice("The calendar has more events than this page reads, so not all of your calendar was read and no free time is shown.")
    fields = [row.get("fields") or {} for row in records]
    result = suggestions(window, [(f.get("starts"), f.get("ends")) for f in fields], None)
    if result["state"] == "incomplete":
        return _notice("Some events cannot be read, so no free time is shown: an event's start or end is incomplete.")
    busy = []
    for row in records:
        s, e = _instant((row.get("fields") or {}).get("starts")), _instant((row.get("fields") or {}).get("ends"))
        if s is not None and e is not None and s < window.ends and e > window.starts:
            busy.append(f"<li class='busy'>{_e(_hm(s, zone))} to {_e(_hm(e, zone))} &middot; {_e(row.get('title', ''))}</li>")
    free = "".join(
        f"<li class='free-slot'>{_e(_hm(datetime.fromisoformat(w['starts']), zone))} to {_e(_hm(datetime.fromisoformat(w['ends']), zone))}</li>"
        for w in result["windows"]
    )
    note = (
        f"<p class='notice'>Only the first {MAX_OPTIONS} free windows are shown.</p>"
        if result["more"]
        else ("" if result["windows"] else "<p class='empty'>No free window of that length in this time.</p>")
    )
    return (
        f"<section class='card'><h2>Free time on {_e(day)}</h2><ul>{free}</ul>{note}</section>"
        f"<section class='card'><h2>Busy time on {_e(day)}</h2><ul>{''.join(busy) or '<li>No events in this window.</li>'}</ul></section>"
    )


def _planner_form(day: str, zone: str) -> str:
    options = "".join(f"<option value='{m}'{' selected' if m == DEFAULT_MINUTES else ''}>{m} minutes</option>" for m in DURATIONS)
    return (
        "<section class='card'><h2>Find a free time</h2>"
        f"<form method='get' action='{ROUTE}'><input type='hidden' name='plan' value='1'>"
        f"<label>Date<input name='day' type='date' value='{_e(day)}' required></label>"
        "<label>From (HH:MM)<input name='from' value='09:00' required></label>"
        "<label>To (HH:MM)<input name='to' value='17:00' required></label>"
        f"<label>Length<select name='minutes'>{options}</select></label>"
        f"<label>Time zone<input name='zone' value='{_e(zone)}' required></label>"
        "<button class='btn' type='submit'>Show free time</button></form></section>"
    )


def _wrap(body: str) -> bytes:
    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas calendar</title><style>{_CSS}</style></head><body>" + open_shell("calendar") + body + close_shell() + "</body></html>"
    )
    return doc.encode("utf-8")


def _page(fetch: Fetch, now: datetime, zone: str, content: str, create: str) -> bytes:
    today = now.astimezone(ZoneInfo(zone)).date().isoformat()
    head = f"<header class='content-head'><h1>Calendar</h1><p class='lead'>Times are read in {_e(zone)}. Today is {_e(today)}.</p></header>"
    return _wrap(head + content + create + _planner_form(today, zone))


def view(query: dict[str, str], fetch: Fetch, now: datetime) -> bytes:
    """GET /calendar: the agenda, or the planner when `plan=1`. Reads only; nothing is written."""
    zone = _zone_name(query.get("zone"))
    if zone is None:
        return _page(fetch, now, DEFAULT_ZONE, _notice("That time zone is not known. Showing times in UTC."), _create_form({}, DEFAULT_ZONE))
    content = _planner(query, fetch, now, zone) if query.get("plan") == "1" else _agenda(fetch, now, zone)
    return _page(fetch, now, zone, content, _create_form({"zone": zone}, zone))


def handle(  # noqa: PLR0911 - one return per refusal or saved event
    path: str, form: dict[str, str], fetch: Fetch, act: Act, now: datetime, new_id: Callable[[], str] = new_record_id
) -> tuple[int, bytes]:
    """POST /calendar/create: one exact event through the Core's `calendar.create`, or the form again with the reason. Nothing else is written."""
    if path != CREATE_PATH:
        return 404, b"Not found"
    values = {key: (form.get(key) or "").strip() for key in ("title", "day", "start", "end", "zone")}
    zone = _zone_name(values["zone"])
    if zone is None:
        return 200, _page(fetch, now, DEFAULT_ZONE, _notice(REFUSALS["unavailable_time_zone"]), _create_form(values, DEFAULT_ZONE))
    title = values["title"]
    if not title or len(title) > MAX_TITLE:
        status = 400
        message = "Enter a title of up to 100 characters. Nothing was saved."
        return status, _page(fetch, now, zone, _notice(message), _create_form(values, zone))

    starts, problem, options = _resolve(f"{values['day']}T{values['start']}", zone, form.get("start_choice"))
    if problem:
        return 200, _page(fetch, now, zone, _notice(problem), _create_form(values, zone))
    if options:
        kept = {"title": title, "day": values["day"], "start": values["start"], "end": values["end"], "zone": zone}
        chooser = _chooser("start_choice", "The start time", options, zone, kept)
        return 200, _page(fetch, now, zone, "", _create_form(values, zone, chooser))
    ends, problem, options = _resolve(f"{values['day']}T{values['end']}", zone, form.get("end_choice"))
    if problem:
        return 200, _page(fetch, now, zone, _notice(problem), _create_form(values, zone))
    if options:
        kept = {"title": title, "day": values["day"], "start": values["start"], "end": values["end"], "zone": zone}
        kept["start_choice"] = form.get("start_choice", "")
        chooser = _chooser("end_choice", "The end time", options, zone, kept)
        return 200, _page(fetch, now, zone, "", _create_form(values, zone, chooser))
    if ends is None or starts is None or ends <= starts:
        return 200, _page(fetch, now, zone, _notice("The end must be after the start. Nothing was saved."), _create_form(values, zone))

    payload = {
        "id": new_id(),
        "date": starts.isoformat(),
        "title": title,
        "fields": {"starts": starts.isoformat(), "ends": ends.isoformat(), "starts_zone": zone, "ends_zone": zone},
    }
    answer = act(CREATE_ACTION, payload)
    if answer is None:
        return 200, _page(fetch, now, zone, _notice("The Core did not accept that. Nothing was changed."), _create_form(values, zone))
    if str(answer.get("status", "done")) != "done":  # the Core's honest outcome: refused, failed or needs_approval is not saved
        reason = str(answer.get("code") or answer.get("status") or "refused").replace("_", " ")
        return 200, _page(fetch, now, zone, _notice(f"Not added to your calendar: {reason}. Nothing was changed."), _create_form(values, zone))
    done = _notice(f"Event saved for {starts.isoformat()} ({zone}).")
    return 200, _page(fetch, now, zone, done + _agenda(fetch, now, zone), _create_form({"zone": zone}, zone))
