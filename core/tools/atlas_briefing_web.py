"""The website's daily briefing panel (UC-014, UC-029, EXP-01), notifications (UC-L25) and watched sources (UC-038).

Every page reads and changes state only through the Core's signed owner routes; no source is read and no figure is computed here. A notification's suggested action
is shown as a link to a local page for the owner to look at: nothing on these pages runs an action. Everything shown is escaped.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atlas_chat_web as chat_web
import atlas_invoice_monitor_web as invoices_web
from atlas_shell import MARK, close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.briefing_inputs import Obligation, extract
from atlas_core.decision_workspace import CURRENCIES, MAX_MONTHS
from atlas_core.watchers import notification_id

BRIEFING = "/v1/briefing"
NOTIFICATIONS = "/v1/notifications"
WATCHERS = "/v1/watchers"
ATTENTION = "/v1/attention"
RECORDS = "/v1/records/"
PAIR_AREAS = {"calendar": "Calendar events", "contacts": "Contacts"}  # the kinds of record the Core reports as possibly recorded twice
LIBRARY_SEARCH = "/v1/library/search"
GET_PAGES = ("/briefing/source", "/notifications", "/notifications/duplicate", "/watchers")
POST_PATHS = frozenset(
    {
        "/briefing/schedule",
        "/briefing/find-mail",
        "/briefing/priority-mail",
        "/notifications/read",
        "/notifications/dismiss",
        "/notifications/preferences",
        "/watchers/settings",
        "/watchers/disconnect",
        "/watchers/invoices",
    }
)
# The briefing areas the owner can choose. The two network areas of the Core are never fetched, so they are not offered.
AREAS = (
    ("attention", "Calendar conflicts and possible duplicates"),
    ("deadlines", "Calendar events, deadlines and follow-ups"),
    ("priority_mail", "Priority mail you marked"),
    ("planned_bills", "Planned bills"),
    ("travel", "Trips"),
    ("unusual_expenses", "Unusual expenses"),
    ("changes", "What changed since you last looked"),
    ("connected_weather", "Weather (optional, connected service)"),
    ("connected_travel_updates", "Travel updates (optional, connected service)"),
)
AREA_NAMES = dict(AREAS) | {"weather": "Weather", "travel_updates": "Live travel updates"}
DEFAULT_AREAS = ("attention", "deadlines", "priority_mail", "planned_bills", "travel", "unusual_expenses", "changes")
REASONS = {
    "not_configured": "no source is set up",
    "not_permitted": "you have not allowed this source",
    "network_off": "it needs the network, which the briefing does not use",
    "unconfirmed": "the reading could not be confirmed",
}
KINDS = {
    "calendar_conflict": ("Calendar conflict", "/calendar"),
    "possible_duplicate": ("Possible duplicate", "/calendar"),
    "storage_pressure": ("Storage", "/settings"),
    "place_reminder": ("Place reminder", "/settings"),
    "deadline": ("Deadline", ""),
    "event": ("Event", "/calendar"),
    "trip": ("Trip", "/pages/travel"),
    "unusual_expense": ("Unusual expense", "/pages/money"),
    "bill_due": ("Planned bill", "/pages/money"),
    "priority_message": ("Priority mail", "/mail"),
    "weather_report": ("Weather", ""),
    "trip_update": ("Travel update", "/pages/travel"),
}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
CATEGORY_NAMES = {
    "bill_due": "Bill due",
    "calendar_conflict": "Calendar conflict",
    "possible_duplicate": "Possible duplicate",
    "unusual_transaction": "Unusual spending",
    "briefing_ready": "Briefing ready",
    "source_changed": "Watched source changed",
    "storage_pressure": "Storage space",
    "place_reminder": "Place reminder",
    "approval_waiting": "Approval waiting",
    "trip_starting": "Trip starting",
}
# A page to look at, never a run: by the suggested action's area, else by the notification's kind (the watcher round keeps no action name).
# Storage opens the storage card on Settings; a possible duplicate opens a page of its own that shows the two records.
_REVIEW_PAGES = {"calendar": "/calendar", "finance": "/pages/money"}
_REVIEW_KINDS = {
    "briefing_ready": "/pages/today",
    "source_changed": "/watchers",
    "calendar_conflict": "/calendar",
    "unusual_transaction": "/pages/money",
    "bill_due": "/pages/money",
    "storage_pressure": "/settings",
    "place_reminder": "/settings",
    "approval_waiting": "/actions",
    "trip_starting": "/pages/travel",
}
_STOPPED = {"source_revoked": "disconnected", "not_permitted": "not allowed", "schedule_finished": "its watch period ended"}
_OPAQUE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TIME = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_EXTERNAL = "connector_"
MAX_RESULTS = 8


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _rows(value: object) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _page(title: str, notice: str, body: str) -> bytes:
    status = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas {_e(title.lower())}</title><style>{_CSS}</style></head><body>{open_shell('home')}<h1>{_e(title)}</h1>{status}{body}"
        f"<p><a href='/home'>Back to Home</a></p>{close_shell()}</body></html>"
    ).encode()


def _button(action: str, label: str, **fields: object) -> str:
    hidden = "".join(f"<input type='hidden' name='{_e(k)}' value='{_e(v)}'>" for k, v in fields.items())
    return f"<form method='post' action='{_e(action)}'>{hidden}<button type='submit'>{_e(label)}</button></form>"


# ---- the briefing ------------------------------------------------------------------------------------------------------------------------------------
def _when(item: dict[str, Any]) -> str:
    days, at = item.get("days_until"), str(item.get("at") or "")
    word = ""
    if isinstance(days, int):
        word = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days, f"in {days} days" if days > 0 else f"{-days} days ago")
    clock = at[11:16] if len(at) > 10 else ""  # noqa: PLR2004  (an ISO date with a time)
    return " ".join(part for part in (word, clock) if part)


def _item_text(item: dict[str, Any]) -> str:
    label = KINDS.get(str(item.get("kind")), ("Item", ""))[0]
    title = str(item.get("title") or "")
    if item.get("kind") == "unusual_expense":
        title = f"{item.get('amount')} {item.get('currency')} in {item.get('category') or 'no category'} (typical {item.get('typical')})"
    when = _when(item)
    return f"{label}: {title}" + (f", {when}" if when else "")


def _item_row(item: dict[str, Any]) -> str:
    urgent = "<strong>Urgent.</strong> " if item.get("priority") == "urgent" else ""
    seen = "New" if item.get("new") else "Listed before"
    return f"<li>{urgent}{_e(_item_text(item))} <small>({seen})</small> <a href='/briefing/source?id={_e(item.get('id'))}'>Source</a></li>"


def _latest(latest: dict[str, Any]) -> str:
    sections = _rows(latest.get("sections"))
    items = [item for section in sections for item in _rows(section.get("items"))]
    items.sort(key=lambda item: (item.get("priority") != "urgent", item.get("days_until") if isinstance(item.get("days_until"), int) else 10**9))
    parts = [f"<p><small>Briefing for {_e(latest.get('period'))}, made {_e(latest.get('generated_at'))}.</small></p>"]
    parts.append(f"<ul>{''.join(_item_row(item) for item in items)}</ul>" if items else "<p>Nothing needs your attention.</p>")
    for section in sections:
        counts = section.get("counts")
        if isinstance(counts, dict) and any(counts.values()):
            parts.append(
                f"<p>Since you last looked: {_e(counts.get('added'))} added, {_e(counts.get('edited'))} edited, "
                f"{_e(counts.get('removed'))} removed. <a href='/changes'>Review changes</a></p>"
            )
        if section.get("omitted"):
            parts.append(f"<p>{_e(section['omitted'])} more in {_e(AREA_NAMES.get(str(section.get('area')), 'a section'))} are not listed.</p>")
    gaps = "".join(
        f"<li>{_e(AREA_NAMES.get(str(row.get('area')), row.get('area')))}: unavailable, {_e(REASONS.get(str(row.get('reason')), 'no reason given'))}.</li>"
        for row in _rows(latest.get("skipped"))
    )
    if gaps:
        parts.append(f"<ul>{gaps}</ul>")
    return "".join(parts)


def _schedule_form(schedule: dict[str, Any] | None) -> str:
    current = schedule or {}
    cadence = current.get("cadence", "daily") if schedule else "daily"
    chosen = current.get("areas") or DEFAULT_AREAS
    options = "".join(
        f"<option value='{value}'{' selected' if value == cadence else ''}>{label}</option>"
        for value, label in (("daily", "Daily"), ("weekdays", "Weekdays"), ("weekly", "Weekly"), ("off", "Off"))
    )
    days = "".join(f"<option value='{n}'{' selected' if n == current.get('weekday') else ''}>{name}</option>" for n, name in enumerate(WEEKDAYS))
    time = f"{current.get('hour', 8):02d}:{current.get('minute', 0):02d}"
    boxes = "".join(
        f"<label><input type='checkbox' name='area_{area}' value='1'{' checked' if area in chosen else ''}> {_e(label)}</label><br>" for area, label in AREAS
    )
    return (
        "<form method='post' action='/briefing/schedule'>"
        f"<label>How often <select name='cadence'>{options}</select></label> "
        f"<label>Time <input type='time' name='time' value='{time}' required></label> "
        f"<label>Day, for weekly <select name='weekday'>{days}</select></label>"
        f"<fieldset><legend>Include</legend>{boxes}</fieldset><button type='submit'>Save briefing</button></form>"
    )


def panel(view: dict[str, Any] | None) -> str:
    """The Home page's briefing panel, from the Core's briefing view."""
    links = "<p><a href='/notifications'>Notifications</a> · <a href='/watchers'>Watched sources</a></p>"
    if not isinstance(view, dict) or "schedule" not in view:
        return f"<section aria-label='Daily briefing'><h2>Daily briefing</h2><p role='status'>The briefing is unavailable.</p>{links}</section>"
    schedule = view["schedule"] if isinstance(view["schedule"], dict) else None
    if schedule is None:
        when = "No briefing is scheduled."
    else:
        when = (
            f"{str(schedule.get('cadence')).capitalize()} at {schedule.get('hour', 0):02d}:{schedule.get('minute', 0):02d} "
            f"({view.get('timezone')}). Next: {view.get('next_at') or 'not set'}."
        )
    latest = view.get("latest")
    shown = _latest(latest) if isinstance(latest, dict) else "<p>No briefing has been made yet.</p>"
    find = (
        "<form method='post' action='/briefing/find-mail'><label>Find a message to mark as priority <input name='query' maxlength='200' required></label> "
        "<button type='submit'>Find</button></form>"
    )
    return (
        f"<section aria-label='Daily briefing'><h2>Daily briefing</h2><p>{_e(when)}</p>{shown}"
        f"<details><summary>Briefing settings</summary>{_schedule_form(schedule)}{find}</details>{links}</section>"
    )


def source_page(link: Any, item_id: str) -> bytes:
    """One briefing item with where it came from, read again now from the Core."""
    view = link.fetch(BRIEFING) if link is not None else None
    latest = view.get("latest") if isinstance(view, dict) else None
    for section in _rows(latest.get("sections") if isinstance(latest, dict) else None):
        for item in _rows(section.get("items")):
            if item.get("id") != item_id:
                continue
            area = str(section.get("area"))
            page = KINDS.get(str(item.get("kind")), ("", ""))[1]
            body = (
                f"<p>{_e(_item_text(item))}</p><p>From: {_e(AREA_NAMES.get(area, area))}. Record: {_e(item.get('record_id'))}. "
                f"Recorded time: {_e(item.get('at') or 'date only or none')}.</p>"
            )
            if page:
                body += f"<p><a href='{page}'>Open the {_e(page.removeprefix('/'))} page</a></p>"
            if item.get("kind") == "priority_message":
                body += _button("/briefing/priority-mail", "Remove from briefing", source_id=item.get("record_id"), include="no")
            return _page("Briefing source", "", body)
    return _page("Briefing source", "", "<p>This item cannot be shown now. It may be resolved, or its source is no longer allowed.</p>")


def _save_schedule(form: dict[str, str], link: Any) -> str:
    cadence, moment = form.get("cadence", ""), _TIME.fullmatch(form.get("time", "")[:5])
    if cadence == "off":
        reply = link.post(f"{BRIEFING}/schedule", {"schedule": None})
        return "Briefing turned off." if reply is not None else "Not saved: the Core refused it."
    areas = [area for area, _ in AREAS if form.get(f"area_{area}")]
    if cadence not in ("daily", "weekdays", "weekly") or moment is None or not areas:
        return "Not saved: choose how often, a time and at least one area."
    schedule: dict[str, Any] = {"cadence": cadence, "hour": int(moment.group(1)), "minute": int(moment.group(2)), "areas": areas}
    if cadence == "weekly":
        day = form.get("weekday", "")
        schedule["weekday"] = int(day) if day in ("0", "1", "2", "3", "4", "5", "6") else 0
    reply = link.post(f"{BRIEFING}/schedule", {"schedule": schedule})
    return "Briefing saved." if reply is not None else "Not saved: the Core refused it."


def _find_mail(form: dict[str, str], link: Any, mail_source: str) -> bytes:
    query = " ".join(form.get("query", "").split())[:200]
    reply = link.post(LIBRARY_SEARCH, {"query": query, "scope": [mail_source]}) if query else None
    if reply is None or reply.get("state") == "denied":
        return _page("Priority mail", "", "<p>Mail could not be searched. It may not be connected or allowed.</p>")
    rows = "".join(
        f"<li>{_e(row.get('title') or 'No subject')}"
        + _button("/briefing/priority-mail", "Include in briefing", source_id=row.get("source_id"), include="yes")
        + "</li>"
        for row in _rows(reply.get("results"))[:MAX_RESULTS]
    )
    return _page("Priority mail", "", f"<ul>{rows}</ul>" if rows else "<p>No message matched.</p>")


def _mark_mail(form: dict[str, str], link: Any) -> str:
    include = form.get("include") == "yes"
    reply = link.post(f"{BRIEFING}/priority-mail", {"source_id": form.get("source_id", ""), "include": include})
    if reply is None:
        return "Not changed: the Core refused it."
    return "The message will be in the next briefing." if include else "The message was removed from the briefing."


# ---- notifications -----------------------------------------------------------------------------------------------------------------------------------
def _notification_row(item: dict[str, Any]) -> str:
    kind, key = str(item.get("kind")), item.get("id")
    page: str | None
    if kind == "possible_duplicate":
        page = f"/notifications/duplicate?id={_e(key)}"
    else:
        page = _REVIEW_PAGES.get(str(item.get("suggested_action") or "").split(".", 1)[0]) or _REVIEW_KINDS.get(kind)
    review = f" <a href='{page}'>Open review</a>" if page else ""
    read = _button("/notifications/read", "Mark read", notification_id=key) if item.get("state") == "unread" else ""
    urgent = " Urgent." if item.get("priority") == "urgent" else ""
    return (
        f"<li><strong>{_e(CATEGORY_NAMES.get(kind, kind))}</strong>.{urgent} {_e(item.get('at'))}. {_e(str(item.get('state')).capitalize())}.{review}"
        f"{read}{_button('/notifications/dismiss', 'Dismiss', notification_id=key)}</li>"
    )


def notifications_page(link: Any, notice: str = "") -> bytes:
    """Render the notifications page from the Core's notification list."""
    reply = link.fetch(NOTIFICATIONS) if link is not None else None
    if reply is None:
        return _page("Notifications", notice, "<p>Notifications are unavailable.</p>")
    rows = "".join(_notification_row(item) for item in _rows(reply.get("notifications")))
    switches = "".join(
        f"<li>{_e(CATEGORY_NAMES.get(str(c.get('category')), c.get('category')))}: {'on' if c.get('on') else 'off'}"
        + _button("/notifications/preferences", "Turn off" if c.get("on") else "Turn on", category=c.get("category"), on="no" if c.get("on") else "yes")
        + "</li>"
        for c in _rows(reply.get("categories"))
    )
    listed = f"<ul>{rows}</ul>" if rows else "<p>No notifications.</p>"
    return _page(
        "Notifications",
        notice,
        f"<p>Normal notifications wait during quiet hours, 22:00 to 07:00. Opening a review changes nothing.</p>{listed}<h2>Categories</h2><ul>{switches}</ul>",
    )


def _pair_records(link: Any, area: str, wanted: set[str]) -> dict[str, dict[str, Any]]:
    """The wanted records, read page by page through the Core's records read until both are found or there is no next page."""
    found: dict[str, dict[str, Any]] = {}
    path, seen = f"{RECORDS}{area}", set()
    while path not in seen:
        seen.add(path)
        reply = link.fetch(path)
        if reply is None:
            break
        found.update({str(row.get("id")): row for row in _rows(reply.get("records")) if row.get("id") in wanted})
        if len(found) == len(wanted) or not reply.get("next_cursor"):
            break
        path = f"{RECORDS}{area}?cursor={reply['next_cursor']}"
    return found


def _record_card(record: dict[str, Any] | None, record_id: str) -> str:
    if record is None:
        return f"<section class='card'><h2>Record {_e(record_id)}</h2><p>This record could not be read now.</p></section>"
    fields = record.get("fields")
    listed = "".join(f"<li>{_e(name)}: {_e(value)}</li>" for name, value in sorted(fields.items())) if isinstance(fields, dict) else ""
    return f"<section class='card'><h2>{_e(record.get('title') or 'No title')}</h2><p>Record {_e(record_id)}.</p><ul>{listed}</ul></section>"


def duplicate_page(link: Any, item_id: str) -> bytes:
    """UC-L25, UC-L23: the two records one possible-duplicate notice is about, read again now. Nothing here merges, edits or removes."""
    title = "Possible duplicate"
    reply = link.fetch(ATTENTION) if link is not None else None
    if reply is None:
        return _page(title, "", "<p>The pair cannot be read now: the Core did not answer.</p>")
    scope = (
        "<p><small>These notices are about calendar events and contacts. Repeated money entries are not shown here: "
        "see the <a href='/pages/money'>Finance page</a>.</small></p><p><a href='/notifications'>Back to notifications</a></p>"
    )
    for item in _rows(reply.get("items")):
        key, area = str(item.get("key")), str(item.get("area"))
        parts = key.split(":")
        if item.get("kind") != "possible_duplicate" or notification_id(key) != item_id or area not in PAIR_AREAS or len(parts) != 3:  # noqa: PLR2004
            continue
        records = _pair_records(link, area, set(parts[1:]))
        cards = "".join(_record_card(records.get(record_id), record_id) for record_id in parts[1:])
        calendar = "<p><a href='/calendar'>Open the calendar page</a></p>" if area == "calendar" else ""
        return _page(title, "", f"<p>{_e(PAIR_AREAS[area])} that may be one thing recorded twice.</p>{cards}{calendar}{scope}")
    gone = "<p>This pair is not on the current attention list. It may have been changed or removed, or the list is too long to show it.</p>"
    return _page(title, "", gone + scope)


def _change_notification(path: str, form: dict[str, str], link: Any) -> str:
    if path == "/notifications/preferences":
        reply = link.post(f"{NOTIFICATIONS}/preferences", {"category": form.get("category", ""), "on": form.get("on") == "yes"})
    else:
        key = form.get("notification_id", "")
        reply = link.post(f"/v1{path}", {"notification_id": key}) if _OPAQUE.fullmatch(key) else None
    return "Saved." if reply is not None else "Not saved: the Core refused it."


# ---- watched sources ---------------------------------------------------------------------------------------------------------------------------------
def _source_name(watcher_id: str) -> str:
    if watcher_id.startswith(_EXTERNAL):
        return "Connected service: " + watcher_id.removeprefix(_EXTERNAL).replace("_", " ")
    return watcher_id.replace("_", " ").capitalize()


def _watcher_card(row: dict[str, Any]) -> str:
    key = str(row.get("watcher_id"))
    state, reason = str(row.get("state")), row.get("stop_reason")
    shown = state.replace("_", " ") + (f", {_STOPPED.get(str(reason), str(reason))}" if reason else "")
    pace = {"morning": "Updated every morning", "asked": "Updated when you ask, in Settings"}.get(str(row.get("pace")))
    rate = pace or (
        f"Cadence: every {_e(row.get('cadence_minutes'))} minutes. Budget: {_e(row.get('polls_today'))} of {_e(row.get('daily_budget'))} reads used today"
    )
    facts = (
        f"<p>State: {_e(shown)}. {rate}.</p>"
        f"<p>Next read: {_e(row.get('next_poll_at') or 'none planned')}. Last read: {_e(row.get('last_poll_at') or 'none')}. "
        f"Changes seen: {_e(row.get('changes_seen'))}. Last change: {_e(row.get('last_change_at') or 'none')}.</p>"
    )
    if row.get("last_poll_catch_up"):  # PRD-4-03: said, not guessed why
        facts += "<p>The last read was a catch-up: it came late, and the reads missed before it were not replayed.</p>"
    if row.get("catch_up_due"):
        facts += "<p>A read is overdue. The next one is a single catch-up read.</p>"
    if state != "stopped":  # PRD-P06: no 24/7 claim; the watch reads only while the Core is up, and says so while it is off
        facts += "<p>Atlas reads this source only while this Core is running. While it is off, nothing is read and nothing is claimed for that time.</p>"
    if state == "stopped":
        return f"<h2>{_e(_source_name(key))}</h2>{facts}"
    paused = state == "paused"
    controls = _button("/watchers/settings", "Resume" if paused else "Pause", watcher_id=key, paused="no" if paused else "yes")
    controls += (
        ""
        if pace
        # a paced source has no minutes or budget to set (UC-038)
        else (
            "<form method='post' action='/watchers/settings'>"
            f"<input type='hidden' name='watcher_id' value='{_e(key)}'>"
            f"<label>Every <input type='number' name='cadence_minutes' min='1' max='1440' value='{_e(row.get('cadence_minutes'))}' required> minutes</label> "
            f"<label>At most <input type='number' name='daily_budget' min='1' max='1440' value='{_e(row.get('daily_budget'))}' required> reads a day</label> "
            "<button type='submit'>Save</button></form>"
        )
    )
    if "prepare_review" in row:  # PRD-4-03: offered only where the Core can draft a review; off until the owner turns it on
        on = row["prepare_review"] is True
        controls += (
            f"<p>Review drafts are {'on' if on else 'off'}: when records change, Atlas prepares at most one review a day on this computer, citing "
            "the changed records. It sends and changes nothing. <a href='/history'>Reviews are listed under Past questions</a>.</p>"
        ) + _button("/watchers/settings", "Turn off review drafts" if on else "Turn on review drafts", watcher_id=key, prepare_review="no" if on else "yes")
    if "background_runs" in row:  # UC-030: off until the owner turns it on
        on = row["background_runs"] is True
        controls += (
            f"<p>Background runs are {'on' if on else 'off'}: a change here starts at most one run a day on this computer. It reads only allowed "
            "sources, and a step that needs approval waits for you.</p>"
        ) + _button(
            "/watchers/settings", "Turn off background runs" if on else "Turn on background runs", watcher_id=key, background_runs="no" if on else "yes"
        )
    if not key.startswith(_EXTERNAL):
        controls += (
            "<form method='post' action='/watchers/disconnect'>"
            f"<input type='hidden' name='watcher_id' value='{_e(key)}'>"
            "<label><input type='checkbox' name='confirm' value='yes' required> Stop Atlas reading this source</label> "
            "<button type='submit'>Disconnect</button></form>"
        )
    return f"<h2>{_e(_source_name(key))}</h2>{facts}{controls}"


def watchers_page(link: Any, notice: str = "") -> bytes:
    """Render the page listing the sources that are being watched."""
    reply = link.fetch(WATCHERS) if link is not None else None
    if reply is None:
        return _page("Watched sources", notice, "<p>Watched sources are unavailable.</p>")
    rows = _rows(reply.get("watchers"))
    # a source that was never allowed has nothing to show: it is named on one line, without controls
    idle = [row for row in rows if row.get("stop_reason") == "not_permitted" and not row.get("last_poll_at") and not row.get("changes_seen")]
    body = "".join(_watcher_card(row) for row in rows if row not in idle) or "<p>No source is being watched.</p>"
    if idle:
        body += f"<p>Not watched, not allowed: {_e(', '.join(_source_name(str(row.get('watcher_id'))) for row in idle))}.</p>"
    note = "<p><small>Atlas indexes no file or mail until you press Index now on the home page, or save or resume that source here.</small></p>"
    return _page("Watched sources", notice, note + body + invoices_web.settings(link.fetch("/v1/invoice-monitor")))


def _change_watcher(form: dict[str, str], link: Any) -> str:
    body: dict[str, Any] = {"watcher_id": form.get("watcher_id", "")}
    if form.get("paused") in ("yes", "no"):
        body["paused"] = form["paused"] == "yes"
    for flag in ("prepare_review", "background_runs"):
        if form.get(flag) in ("yes", "no"):
            body[flag] = form[flag] == "yes"
    for key in ("cadence_minutes", "daily_budget"):
        if key in form:
            if not re.fullmatch(r"[0-9]{1,4}", form[key]):
                return "Not saved: enter whole numbers."
            body[key] = int(form[key])
    return "Saved." if link.post(f"{WATCHERS}/settings", body) is not None else "Not saved: the Core refused it."


# ---- the routes --------------------------------------------------------------------------------------------------------------------------------------
def get(path: str, query: dict[str, list[str]], link: Any) -> bytes:
    """Route a GET request for the briefing pages to the right page renderer."""
    if path == "/notifications":
        return notifications_page(link)
    if path == "/notifications/duplicate":
        return duplicate_page(link, query.get("id", [""])[0][:64])
    if path == "/watchers":
        return watchers_page(link)
    return source_page(link, query.get("id", [""])[0][:64])


def _disconnect(form: dict[str, str], link: Any) -> str:
    if form.get("confirm") != "yes":
        return "Not disconnected: confirm first."
    done = link.withdraw(form.get("watcher_id", ""))
    return "Disconnected. Atlas no longer reads this source." if done else "Not disconnected: the Core did not change it."


def handle(path: str, form: dict[str, str], link: Any, mail_source: str) -> bytes:
    """One owner action. Each is at most one signed Core change; the page then shows the Core's current state."""
    if link is None:
        return _page("Atlas", "", "<p>The Core is not connected, so nothing was changed.</p>")
    if path == "/briefing/find-mail":
        return _find_mail(form, link, mail_source)
    if path.startswith("/briefing/"):
        notice = _save_schedule(form, link) if path == "/briefing/schedule" else _mark_mail(form, link)
        return _page("Daily briefing", notice, panel(link.fetch(BRIEFING)))
    if path.startswith("/notifications/"):
        return notifications_page(link, _change_notification(path, form, link))
    if path == "/watchers/invoices":
        return watchers_page(link, invoices_web.change(link, form))
    return watchers_page(link, _disconnect(form, link) if path == "/watchers/disconnect" else _change_watcher(form, link))


# ---- Today: one thing that matters now, what changed, and the next confirmed commitments. Read from the Core on each visit. --------------------

TODAY_PATH, TODAY_SOURCE = "/today", "/today/source"
GOALS = "/v1/goals"
# record kind -> (the owner's word for it, the field that is a commitment date)
COMMITMENTS = {
    "admin": ("Paperwork", "due_on"),
    "projects": ("Projects", "due_on"),
    "commitments": ("Commitments", "due_on"),
    "calendar": ("Calendar", "starts"),
    "travel": ("Trips", "starts"),
}
RECORD_PAGES = 4  # pages of one kind read per visit
SOON_DAYS = 14
RENEWAL_DAYS = 30  # a renewal wants a decision this far ahead
COMING_SHOWN = 8  # later entries past this many are counted, not listed, unless they fall in the fourteen-day strip
SNOOZE_DAYS = 7
CHOICE_PATH = "/today/choose"
CHOICE_PREFIX = "today-"  # the owner's dismiss and snooze choices are notes records with these ids
CHOICE_PAGES = 20
_CHOICE = re.compile(r"dismissed|snoozed:([0-9]{4}-[0-9]{2}-[0-9]{2})")
# the kinds of opportunity the owner can mute as a whole: name -> (the owner's words, how that kind's line starts)
MUTABLE = {"return": ("return windows", "Opportunity: "), "goal": ("goal steps", "Goal step: "), "renewal": ("renewals", "Paperwork: renews ")}
STEP_PATH = "/today/prepare-step"
_FIGURE = re.compile(r"[0-9]+(?:[.,:/-][0-9]+)*")
WEEK_DAYS, STRIP_DAYS = 7, 14
_RECORD_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
SOURCE_FILE = "/v1/evidence/attention-source"  # the original behind one listed invoice, by the Core's source id and version
# the Core's unpaid-invoice line: payee, currency and amount, due date, then the source file's name, which may be cut and is only shown (see atlas_core.briefing_inputs._title)
_INVOICE_LINE = re.compile(
    r"(?P<payee>.+?): (?P<currency>[A-Z]{3}) (?P<amount>[0-9]{1,12}(?:\.[0-9]{1,2})?) due (?P<due>[0-9]{4}-[0-9]{2}-[0-9]{2}); "
    r"no recorded payment found\. Source: (?P<name>.+)"
)
CONFLICT_KEY = re.compile(r"conflict:([A-Za-z0-9._-]{1,128}):([A-Za-z0-9._-]{1,128})")  # the Core's key for an overlap: the first and second event
_FLAGS = {
    "calendar_conflict": "Two events overlap",
    "possible_duplicate": "Possibly recorded twice",
    "storage_pressure": "Disk space is low",
    "unpaid_invoice": "Invoice with no recorded payment",
}

CHANGES_SHOWN = 10  # rows of the What changed timeline
CHANGE_FILTERS = (("all", "All"), ("added", "Added"), ("edited", "Edited"), ("removed", "Removed"))
_PLAIN_AMOUNT = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")  # what the comparison page accepts; anything else offers no comparison


class Offer(NamedTuple):
    """A payment one Today line stands for, with the record behind it: what a comparison can be prepared from."""

    what: str
    amount: str
    currency: str
    due: str
    source: str
    basis: str
    months: str = "1"

    @property
    def ref(self) -> str:
        """Bound to the figures shown, so a record that changed since the page was made prepares nothing."""
        return hashlib.sha256("\x00".join((self.what, self.amount, self.currency, self.due, self.basis, self.months)).encode()).hexdigest()[:32]


# (rank, date, title, why, link, action words): the lowest rank and then the earliest date come first
Entry = tuple[int, date, str, str, str, str]


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _fields(row: dict[str, Any]) -> dict[str, Any]:
    fields = row.get("fields")
    return fields if isinstance(fields, dict) else {}


def _source_link(kind: str, ident: str, other: str | None = None) -> str:
    """The local page behind a Today line. `other` names the second event of a calendar conflict (the first of the pair)."""
    fields = {"kind": kind, "id": ident} | ({"with": other} if other else {})
    return TODAY_SOURCE + "?" + urlencode(fields)


def _records(link: Any, kind: str, notes: list[str], word: str = "", pages: int = RECORD_PAGES) -> list[dict[str, Any]]:
    word = word or COMMITMENTS[kind][0]
    rows: list[dict[str, Any]] = []
    path = f"{RECORDS}{kind}"
    for _ in range(pages):
        reply = link.fetch(path)
        if reply is None:
            notes.append(f"{word}: could not be read.")
            return rows
        rows += _rows(reply.get("records"))
        if not reply.get("next_cursor"):
            return rows
        path = f"{RECORDS}{kind}?cursor={reply['next_cursor']}"
    notes.append(f"{word}: only the newest {len(rows)} records were read.")
    return rows


def _from_records(link: Any, today: date, notes: list[str], offers: dict[Entry, Offer]) -> tuple[list[Entry], list[Entry]]:
    """(what needs the owner now, the future commitments) from due dates, event dates and the owner's own follow-up priority."""
    now: list[Entry] = []
    coming: list[Entry] = []
    for kind, (word, field) in COMMITMENTS.items():
        for row in _records(link, kind, notes):
            fields = _fields(row)
            if fields.get("status") == "resolved" or fields.get("journey_status") == "not_taken":
                continue
            ident = str(row.get("id"))
            title, href = str(row.get("title") or ident), _source_link(kind, ident)
            high = fields.get("follow_up_priority") == "high"
            day = _day(fields.get(field) or (row.get("date") if field == "starts" else ""))
            renewal = _day(fields.get("renewal_on")) if kind == "admin" else None
            if renewal is not None:
                _add_renewal(renewal, today, title, href, fields, now, coming, offers=offers)
                if day in (None, renewal):
                    continue
            if day is None:
                if high:
                    now.append((3, date.max, title, f"{word}: you marked this high priority.", href, "Open the record"))
                continue
            away = (day - today).days
            if field == "starts" and away < 0:
                continue
            verb = "starts" if field == "starts" else "is due"
            why = f"{word}: {verb} {day.isoformat()}" + (", which has passed" if away < 0 else "") + ("; high priority" if high else "") + "."
            entry = (0 if away < 0 else 2, day, title, why, href, "Open the record")
            if away >= 0:
                coming.append(entry)
            if away < 0 or (field == "due_on" and (away <= SOON_DAYS or high)) or (field == "starts" and away == 0):
                now.append(entry)
    return now, coming


def _add_renewal(  # noqa: PLR0913 - one entry, the lists it joins and what it was read from
    day: date, today: date, title: str, href: str, fields: dict[str, Any], now: list[Entry], coming: list[Entry], *, offers: dict[Entry, Offer]
) -> None:
    """A saved renewal date: a decision to make, with the record's own repeat period as the comparison's horizon."""
    away = (day - today).days
    why = f"Paperwork: renews {day.isoformat()}" + (", which has passed" if away < 0 else "") + "."
    entry = (0 if away < 0 else 2, day, title, why, href, "Open the record")
    every = str(fields.get("renewal_every_months") or "")
    offers[entry] = Offer(title, "", "", day.isoformat(), href, "renewal", every or "1")
    if away >= 0:
        coming.append(entry)
    if away <= RENEWAL_DAYS:
        now.append(entry)


def _from_returns(link: Any, today: date, notes: list[str]) -> list[Entry]:
    """Return windows still open and closing soon: something the owner can still act on."""
    out: list[Entry] = []
    for row in _records(link, "inventory", notes, "Home items"):
        fields = _fields(row)
        day = _day(fields.get("return_by"))
        if day is None or fields.get("ownership_status") in ("returned", "sold") or not 0 <= (day - today).days <= SOON_DAYS:
            continue
        title = str(row.get("title") or row.get("id"))
        why = f"Opportunity: it can be returned until {day.isoformat()}."
        out.append((2, day, title, why, "/pages/energy", "Open Home records"))
    return out


def _from_goals(link: Any, today: date, notes: list[str]) -> list[Entry]:
    """Open goal steps with a due date that has passed or is near."""
    found = link.fetch(GOALS)
    if found is None:
        notes.append("Goals: could not be read.")
    out: list[Entry] = []
    for goal in _rows((found or {}).get("goals")):
        for step in _rows(goal.get("milestones")):
            day = _day(step.get("due"))
            if day is None or step.get("state") != "open" or (day - today).days > SOON_DAYS:
                continue
            why = f"Goal step: due {day.isoformat()}" + (", which has passed" if day < today else "") + f", for: {goal.get('text')}."
            out.append((0 if day < today else 2, day, str(step.get("title")), why, "/goals", "Open Goals"))
    return out


def _match_bills(entries: list[Entry], offers: dict[Entry, Offer]) -> None:
    """A renewal or other dated record takes a figure only from the one planned bill that has exactly its name."""
    bills: dict[str, list[Offer]] = {}
    for offer in offers.values():
        if offer.basis == "planned bill":
            bills.setdefault(offer.what.casefold(), []).append(offer)
    for entry in entries:
        own = offers.get(entry)
        found = bills.get(entry[2].casefold(), [])
        if len(found) != 1 or (own is not None and own.basis != "renewal") or entry[1] in (date.min, date.max):
            continue
        basis = "renewal" if own else "dated record"
        offers[entry] = Offer(entry[2], found[0].amount, found[0].currency, entry[1].isoformat(), entry[4], basis, own.months if own else "1")


def _collect(link: Any, today: date, notes: list[str], offers: dict[Entry, Offer]) -> tuple[list[Entry], list[Entry]]:
    """Everything Today could show, ranked: (what needs the owner now, the future commitments), before the owner's own choices."""
    now, coming = _from_records(link, today, notes, offers)
    bills_now, bills_coming = _from_money(link, today, notes, offers)
    goals, returns = _from_goals(link, today, notes), _from_returns(link, today, notes)
    now = sorted(now + bills_now + goals + returns + _from_core_notices(link, today, notes, offers))
    coming = coming + bills_coming + [e for e in goals + returns if e[1] >= today]
    _match_bills(now + coming, offers)
    return now, coming


def item_ref(entry: Entry) -> str:
    """Names one Today item by what it says, so a new date or figure is a new item and shows again. Passing its date alone does not."""
    _, _, title, why, href, _ = entry
    return hashlib.sha256("\x00".join((href, title, why.replace(", which has passed", ""))).encode()).hexdigest()[:32]


def _choices(link: Any, notes: list[str]) -> dict[str, dict[str, Any]]:
    """The owner's stored dismiss and snooze choices, by item."""
    rows = _records(link, "notes", notes, "Hidden items", CHOICE_PAGES)
    return {str(r["id"])[len(CHOICE_PREFIX) :]: r for r in rows if str(r.get("id", "")).startswith(CHOICE_PREFIX)}


def _hidden_until(row: dict[str, Any] | None, today: date) -> str:
    """Why an item is hidden now ("dismissed", or the date it comes back), or "" when it shows."""
    found = _CHOICE.fullmatch(str(_fields(row or {}).get("text") or ""))
    if found is None:
        return ""
    if found[1] is None:
        return "dismissed"
    back = _day(found[1])
    return f"comes back {found[1]}" if back is not None and today < back else ""


def kind_of(entry: Entry) -> str:
    """Return the name of the mutable item kind an entry belongs to, or an empty string."""
    return next((name for name, (_, start) in MUTABLE.items() if entry[3].startswith(start)), "")


def kind_ref(name: str) -> str:
    """Return a stable reference for a mutable item kind, derived from its name."""
    return hashlib.sha256(f"kind:{name}".encode()).hexdigest()[:32]


def _choice_form(ref: str, choices: tuple[tuple[str, str], ...]) -> str:
    buttons = "".join(f"<button type='submit' name='choice' value='{value}'>{label}</button>" for value, label in choices)
    return f"<form method='post' action='{CHOICE_PATH}'><input type='hidden' name='ref' value='{_e(ref)}'>{buttons}</form>"


def _hide_control(entry: Entry) -> str:
    if entry[0] == 1:  # a waiting approval is decided on its own page, never hidden from here
        return ""
    form = _choice_form(item_ref(entry), (("snooze", "Snooze one week"), ("dismiss", "Dismiss")))
    if kind := kind_of(entry):
        form += _choice_form(kind, (("mute", f"Mute all {MUTABLE[kind][0]}"),))
    return f"<details class='choose'><summary aria-label='Snooze or dismiss: {_e(entry[2])}'>Not now</summary>{form}</details>"


def _muted(choices: Mapping[str, dict[str, Any]]) -> list[str]:
    return [name for name in MUTABLE if _fields(choices.get(kind_ref(name)) or {}).get("text") == "muted"]


def _hidden_list(hidden: list[tuple[Entry, str]], muted: list[str]) -> str:
    if not hidden and not muted:
        return ""
    kinds = "".join(
        f"<li><div>All {MUTABLE[name][0]}<small>muted</small>{_choice_form(name, (('unmute', f'Unmute {MUTABLE[name][0]}'),))}</div></li>" for name in muted
    )
    rows = "".join(
        f"<li><div><a href='{_e(entry[4])}'>{_e(entry[2])}</a><small>{_e(until)}</small>{_choice_form(item_ref(entry), (('restore', 'Restore'),)) if until != 'muted' else ''}</div></li>"
        for entry, until in hidden
    )
    return f"<details class='choose hidden-items'><summary>Hidden by you ({len(hidden) or len(muted)})</summary><ul>{kinds}{rows}</ul></details>"


def choose(link: Any, form: Mapping[str, str], today: date) -> bool:
    """Store one dismiss, snooze or restore for an item Today lists now, or a mute or unmute of one kind of opportunity, as a notes record
    through the Action Gateway. True when stored."""
    choice, ref = form.get("choice"), form.get("ref", "")
    if link is None or choice not in ("dismiss", "snooze", "restore", "mute", "unmute"):
        return False
    notes: list[str] = []
    if choice in ("mute", "unmute"):
        if ref not in MUTABLE:
            return False
        ref = kind_ref(ref)
    else:
        now, coming = _collect(link, today, notes, {})
        if not any(entry[0] != 1 and item_ref(entry) == ref for entry in now + coming):
            return False
    text = {
        "dismiss": "dismissed",
        "snooze": f"snoozed:{(today + timedelta(days=SNOOZE_DAYS)).isoformat()}",
        "restore": "shown",
        "mute": "muted",
        "unmute": "shown",
    }[choice]
    row = _choices(link, notes).get(ref)
    payload = {"id": CHOICE_PREFIX + ref, "date": today.isoformat(), "title": "Atlas Today choice", "fields": {"text": text}}
    name, extra = ("notes.create", {}) if row is None else ("notes.edit", {"expected_version": row.get("version")})
    reply = link.today_choice(name, {**payload, **extra})
    return bool(reply) and reply.get("status") == "done"


def step_question(entry: Entry) -> str:
    """The one plain-language request the local model gets for a Today item. The Core gathers permitted records for it before any answer."""
    return f"What should I do next about {entry[2]}? {entry[3]}"


def start_step(link: Any, ref: str, today: date) -> str | None:
    """Ask the local model to prepare the next step for one item Today lists now. Returns the task id."""
    if link is None:
        return None
    now, coming = _collect(link, today, [], {})
    entry = next((e for e in now + coming if item_ref(e) == ref), None)
    return None if entry is None else chat_web.start(link, step_question(entry))


def _figures(text: str) -> set[str]:
    """Every number, date and time in a text, with amounts compared by value (49.9 is 49.90; 1,200 is 1200)."""
    out = set()
    for token in _FIGURE.findall(re.sub(r"(?<=[0-9]),(?=[0-9]{3}(?![0-9]))", "", text)):
        out.add(str(Decimal(token).normalize()) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", token) else token)
    return out


def checked(text: str, supported: str) -> bool:
    """Every figure and currency code the model wrote is in the item's own line or in a passage it cited."""
    currencies = {code for code in CURRENCIES if re.search(rf"\b{code}\b", text)}
    return _figures(text) <= _figures(supported) and all(re.search(rf"\b{code}\b", supported) for code in currencies)


def _fixed_step(entry: Entry) -> str:
    return {
        "renewal": "Read the record's terms and date, then compare renewing with one other option.",
        "return": "Decide whether to keep it, and return it before the window closes.",
        "goal": "Open the goal and do this step, or move its date.",
    }.get(kind_of(entry), "Open the record, check its date and figures, then act on it or snooze it.")


def _step_block(link: Any, entry: Entry, task_id: str) -> str:
    """The lead's next step: a button, then the model's prepared words if every figure in them is supported, else the fixed rule."""
    button = (
        f"<form method='post' action='{STEP_PATH}'><input type='hidden' name='ref' value='{item_ref(entry)}'>"
        "<button type='submit'>Prepare next step</button></form>"
    )
    record = link.task(task_id, "") if task_id and hasattr(link, "task") else None
    if record is None or chat_web.asked_words(task_id, record) != step_question(entry):
        return f"<div class='next-step'>{button}</div>"
    if record.get("state") not in chat_web.TERMINAL:
        return f"<div class='next-step' role='status'><p>Preparing from your permitted records.</p><p><a href='/today?step={_e(task_id)}'>Refresh</a></p></div>"
    answer = (link.task(task_id, "answer") if record.get("state") in ("completed", "partially_completed") else None) or {}
    text = str(answer.get("answer") or "").strip()
    quotes = " ".join(str(c.get("quote") or "") for c in _rows(answer.get("citations")))
    if text and checked(text, f"{entry[2]} {entry[3]} {quotes}"):
        return (
            f"<div class='next-step'><p><strong>Prepared by your local model</strong></p><p>{_e(text)}</p>"
            f"<p><a href='/home?task={_e(task_id)}'>Check its sources</a></p></div>"
        )
    why = "it stated a figure that your records do not show" if text else "no answer was written"
    return f"<div class='next-step'><p><strong>Next step (fixed rule; the model's was not used: {why})</strong></p><p>{_e(_fixed_step(entry))}</p></div>"


def choice_failed() -> bytes:
    """Render the page shown when a chosen briefing item cannot be changed."""
    return _page("Today", "", f"<p role='status'>Nothing was changed: that item is not listed now, or the choice could not be stored.</p>{_back()}")


def _from_money(link: Any, today: date, notes: list[str], offers: dict[Entry, Offer]) -> tuple[list[Entry], list[Entry]]:
    summary = link.fetch("/v1/finance/summary")
    if summary is None or summary.get("state") == "denied":
        notes.append("Money: not connected or not allowed, so no bill is shown.")
        return [], []
    if summary.get("state") == "failed":
        notes.append("Money: the records do not agree with each other, so no figure is shown.")
        return [], []
    now: list[Entry] = []
    coming: list[Entry] = []
    for bill in _rows(summary.get("planned_bills")):
        day = _day(bill.get("due_date"))
        if day is None or bill.get("payment_state") == "confirmed":
            continue
        away = (day - today).days
        why = f"Planned bill of {bill.get('amount')} {bill.get('currency')} due {day.isoformat()}; no payment is confirmed."
        entry = (0 if away < 0 else 2, day, str(bill.get("description")), why, "/pages/money", "Open Money records")
        offers[entry] = Offer(str(bill.get("description")), str(bill.get("amount")), str(bill.get("currency")), day.isoformat(), "/pages/money", "planned bill")
        if away >= 0:
            coming.append(entry)
        if away <= SOON_DAYS:
            now.append(entry)
    return now, coming


def _from_core_notices(link: Any, today: date, notes: list[str], offers: dict[Entry, Offer]) -> list[Entry]:
    """Approvals waiting for the owner, and the Core's own conflicts and duplicates."""
    out: list[Entry] = []
    pending = link.fetch("/v1/actions/pending")
    if pending is None:
        notes.append("Approvals: could not be read.")
    for row in _rows((pending or {}).get("items")):
        why = f"Expires {row.get('expires_at')}. Nothing happens without you."
        out.append((1, date.min, f"Waiting for your decision: {row.get('action')}", why, "/actions", "Review"))
    attention = link.fetch(ATTENTION)
    if attention is None:
        notes.append("Conflicts and duplicates: could not be checked.")
    elif attention.get("more"):  # the Core cut its list at its bound: say so, so the owner knows more exist
        notes.append("Conflicts and duplicates: the list is longer than shown, so more are not listed.")
    for row in _rows((attention or {}).get("items")):
        kind, ident = str(row.get("kind")), str(row.get("record_id"))
        href = "/settings" if kind == "storage_pressure" else _source_link(str(row.get("area") or "calendar"), ident)
        pair = CONFLICT_KEY.fullmatch(str(row.get("key") or ""))
        if kind == "calendar_conflict" and pair is not None and pair.group(2) == ident:  # the key names both events; the source page shows both
            href = _source_link("calendar", ident, pair.group(1))
        if kind == "unpaid_invoice":  # the Core's line is the evidence: payee, amount, due date and source file; the day is the invoice's own due date
            why = str(row.get("title"))
            due = _day(row.get("due_on")) or date.min
            entry = (0 if row.get("priority") == "urgent" else 2, due, _FLAGS[kind], why, _source_link("documents", ident), "See evidence")
            line = _INVOICE_LINE.fullmatch(why)
            if line is not None:
                offers[entry] = Offer(line["payee"], line["amount"], line["currency"], line["due"], entry[4], "unpaid invoice")
            out.append(entry)
            continue
        rank = 0 if row.get("priority") == "urgent" else 2
        out.append((rank, today, _FLAGS.get(kind, kind), str(row.get("title") or ident), href, "Open"))
    return out


def _changed(link: Any) -> str:
    reply = link.post("/v1/changes/page", {"cursor": None})
    summary = (reply or {}).get("summary")
    if not isinstance(summary, dict):
        return "<p role='status'>Changes could not be read.</p>"
    if summary.get("state") == "no_baseline":
        return "<p>Nothing to compare with yet. <a href='/changes'>Mark what you have seen</a> to start.</p>"
    rows, shown = "", Counter()
    known = [row for row in _rows(summary.get("records")) if str(row.get("domain")) in COMMITMENTS]
    for row in sorted(known, key=lambda r: (str(r.get("at")), str(r.get("id"))), reverse=True)[:CHANGES_SHOWN]:
        kind, change = str(row.get("domain")), str(row.get("change"))
        href = "/changes" if change == "removed" else _source_link(kind, str(row.get("id")))
        day = _day(row.get("at"))
        shown[change] += 1
        rows += (
            f"<li data-change='{_e(change)}'><span class='badge'>{_e(change.capitalize())}</span><div><a href='{_e(href)}'>{_e(row.get('title'))}</a>"
            f"<small>{_e(COMMITMENTS[kind][0])}{f' · {day.isoformat()}' if day else ''}</small></div></li>"
        )
    counts = summary.get("counts") or {}
    head = (
        f"<p class='muted'>Since {_e(str(summary.get('since'))[:10])}: {_e(counts.get('added', 0))} added, "
        f"{_e(counts.get('edited', 0))} edited, {_e(counts.get('removed', 0))} removed. <a href='/changes'>All changes</a></p>"
    )
    if not rows:
        return head
    total = sum(shown.values())
    filters = "".join(
        f"<button type='button' data-change-filter='{key}' aria-pressed='{'true' if key == 'all' else 'false'}'"
        f"{'' if key == 'all' or shown[key] else ' disabled'}>{label} ({total if key == 'all' else shown[key]})</button>"
        for key, label in CHANGE_FILTERS
    )
    return head + f"<div class='change-filters' role='group' aria-label='Filter what changed'>{filters}</div><ul class='plan' id='timeline'>{rows}</ul>"


def _badge(rank: int, on: date) -> str:
    if on in (date.min, date.max) or rank == 1:
        return "<span class='badge warn'>Now</span>"
    return f"<span class='badge{' warn' if rank == 0 else ''}'><b>{on.day}</b> {on.strftime('%b')}</span>"


def _bucket(entry: Entry, today: date) -> str:
    """Which summary tile an entry is counted under: waiting on the owner, within seven days, or later."""
    rank, on = entry[0], entry[1]
    if rank in (0, 1, 3) or on == date.min:
        return "waiting"
    return "week" if (on - today).days <= WEEK_DAYS else "later"


def _lines(entries: list[Entry], today: date, lead: Entry | None = None) -> str:
    out = ""
    for entry in entries:
        rank, on, title, why, href, _words = entry
        day = "" if on in (date.min, date.max) else on.isoformat()
        out += (
            f"<li data-bucket='{_bucket(entry, today)}' data-day='{day}'>{_badge(rank, on)}"
            f"<div><a href='{_e(href)}'>{_e(title)}</a><small>{_e(why)}</small>{'' if entry == lead else _hide_control(entry)}</div></li>"
        )
    return f"<ul class='plan'>{out}</ul>"


def _summary(entries: list[Entry], today: date) -> str:
    """Counts and a fourteen-day strip of the listed entries; each is a button that narrows the list below. Nothing for an empty list."""
    if not entries:
        return ""
    buckets = Counter(_bucket(entry, today) for entry in entries)
    tiles = "".join(
        f"<button type='button' class='tile-filter' data-filter='bucket:{key}' aria-pressed='false'{'' if buckets[key] else ' disabled'}>"
        f"<b>{buckets[key]}</b><span>{label}</span></button>"
        for key, label in (("waiting", "Waiting"), ("week", "Next 7 days"), ("later", "Later"))
    )
    days = [today + timedelta(days=step) for step in range(STRIP_DAYS)]
    per_day = Counter(entry[1] for entry in entries)
    most = max((per_day[day] for day in days), default=0) or 1
    strip = "".join(
        f"<button type='button' class='day' data-filter='day:{day.isoformat()}' aria-pressed='false'{'' if per_day[day] else ' disabled'} "
        f"aria-label='{day.day} {day.strftime('%B')}: {per_day[day]} listed'>"
        f"<i style='height:{round(40 * per_day[day] / most)}px'></i><span>{day.strftime('%a')[0]}</span><em>{day.day}</em></button>"
        for day in days
    )
    return (
        f"<section class='glance' aria-label='At a glance'><div class='tiles3'>{tiles}</div>"
        f"<p class='strip-head'>Next 14 days</p><div class='strip'>{strip}</div>"
        "<p class='muted hint'>Choose a number or a day to narrow the list, with a mouse, touch or the keyboard.</p></section>"
    )


def _today_body(link: Any, today: date, step: str = "") -> str:
    notes: list[str] = []
    offers: dict[Entry, Offer] = {}
    now, coming = _collect(link, today, notes, offers)
    choices = _choices(link, notes)
    hidden: dict[Entry, str] = {}
    for entry in now + coming:
        if entry[0] != 1 and (until := _hidden_until(choices.get(item_ref(entry)), today)):
            hidden[entry] = until
    muted = _muted(choices)
    for entry in now + coming:
        if kind_of(entry) in muted and entry[1] >= today:  # a muted kind hides only what has not passed
            hidden[entry] = "muted"
    now = [entry for entry in now if entry not in hidden]
    lead = now[0] if now else None
    coming = sorted({entry for entry in coming if entry != lead and entry not in hidden})
    later = [e for e in coming[COMING_SHOWN:] if not 0 <= (e[1] - today).days < STRIP_DAYS]
    coming = [entry for entry in coming if entry not in later]
    waiting = [entry for entry in now[1:] if entry not in coming]
    # The lead is shown above the list; when its day falls in the fourteen-day strip it is also listed, so the strip's day can narrow to it.
    lead_in_strip = lead is not None and 0 <= (lead[1] - today).days < STRIP_DAYS
    shown = sorted([lead, *coming]) if lead_in_strip else coming
    if lead is not None:
        rank, on, title, why, href, words = lead
        kind = {0: "Overdue", 1: "Your approval", 3: "High priority"}.get(rank, "Due today" if on == today else "Coming due")
        first = (
            f"<section class='lead-item' aria-label='Needs you now'><span class='kind'>{kind}</span>"
            f"<p class='value'>{_e(title)}</p><p>{_e(why)}</p><a class='btn' href='{_e(href)}'>{_e(words)}</a>{_compare_link(offers.get(lead))}{_step_block(link, lead, step) if rank != 1 else ''}"
            f"{_hide_control(lead)}</section>"
        )
    else:
        quiet = "Nothing was found in what could be read." if notes else "Nothing needs attention."
        first = f"<section class='quiet-day' aria-label='Needs you now'><p>{_e(quiet)}</p></section>"
    gaps = f"<div class='gaps' role='status'><strong>Not complete</strong><ul>{''.join(f'<li>{_e(n)}</li>' for n in notes)}</ul></div>" if notes else ""
    also = f"<h2>Also waiting</h2>{_lines(waiting, today)}" if waiting else ""
    none = "Nothing else is coming up." if lead is not None else "No coming commitment was found."
    listed = _lines(shown, today, lead) if shown else f"<p class='muted'>{none}</p>"
    if later:
        listed += f"<p class='muted'>{len(later)} later dated items are not listed here. <a href='/calendar'>Calendar</a></p>"
    listed += _hidden_list(list(hidden.items()), muted)
    glance = _summary(waiting + shown, today)
    changed = _changed(link)
    status = "<p class='showing' role='status' hidden><span></span> <button type='button' data-filter='all'>Show all</button></p>" if glance else ""
    return (
        f"<div class='today-grid{'' if glance else ' single'}'><div class='today-lead'>{first}</div>{glance}"
        f"<div class='today-list'>{status}<div id='plans'>{also}<h2>Coming up</h2>{listed}</div>"
        f"<h2>What changed</h2>{changed}{gaps}</div></div>{f'<script>{TODAY_SCRIPT}</script>' if glance else ''}"
        f"{f'<script>{CHANGE_SCRIPT}</script>' if 'data-change-filter' in changed else ''}"
    )


def _preparable(offer: Offer) -> bool:
    if offer.basis == "renewal" and not offer.amount:
        return True
    return offer.currency in CURRENCIES and _PLAIN_AMOUNT.fullmatch(offer.amount) is not None


def _compare_link(offer: Offer | None) -> str:
    if offer is None or not _preparable(offer):
        return ""
    return f" <a href='/today/decision?prepare={offer.ref}'>Compare options</a>"


def prepared_decision(link: Any, ref: str, today: date) -> tuple[dict[str, str], str]:
    """(draft comparison, its evidence line) for one payment Today lists, read again now; nothing is filled when that payment is not listed now.

    Only the recorded amount is filled. No alternative, saving or hours are made up: those are the owner's to enter."""
    offers: dict[Entry, Offer] = {}
    if link is not None:
        _collect(link, today, [], offers)
    offer = next((o for o in offers.values() if o.ref == ref and _preparable(o)), None)
    if offer is None:
        return {}, "<p role='status'>That payment is not listed with these figures now, so nothing is filled in.</p>"
    renewal = offer.basis == "renewal"
    months = offer.months if offer.months.isdigit() and 1 <= int(offer.months) <= MAX_MONTHS else "1"
    draft = {
        "title": f"{offer.what}: {'renews' if renewal else 'due'} {offer.due}"[:120],
        "months": months,
        "currency": offer.currency,
        "priority": "cost",
        "name1": "Renew as recorded" if renewal else "Pay as recorded",
        "name2": "Another way (your figures)",
    }
    if offer.amount:
        draft |= {"upfront1": offer.amount, "monthly1": "0"}
        figure = f"{_e(offer.amount)} {_e(offer.currency)}"
        if offer.basis in ("renewal", "dated record"):
            figure += " (from the <a href='/pages/money'>planned bill</a> of the same name)"
    else:
        figure = "no recorded amount, so none is filled in"
    note = (
        f"<p role='status'>Prepared from your {_e(offer.basis)}, read just now: {_e(offer.what)}, {figure}, "
        f"{'renews' if renewal else 'due'} {_e(offer.due)}. <a href='{_e(offer.source)}'>Show source</a>. The horizon of {months} month(s) "
        "and the priority are assumptions you can edit, as is every figure. Add what is missing, then compare. Nothing is saved, paid or sent.</p>"
    )
    return draft, note


# Narrows the What changed timeline to one kind of change. Without script every change is shown.
CHANGE_SCRIPT = """
(function(){
  var buttons=document.querySelectorAll('.today [data-change-filter]');
  Array.prototype.forEach.call(buttons,function(button){button.onclick=function(){
    var wanted=button.getAttribute('data-change-filter');
    Array.prototype.forEach.call(document.querySelectorAll('#timeline li'),function(li){li.hidden=wanted!=='all'&&li.getAttribute('data-change')!==wanted;});
    Array.prototype.forEach.call(buttons,function(other){other.setAttribute('aria-pressed',other===button?'true':'false');});
  };});
})();
"""


# Narrows the listed entries to one tile or one day. Without script every entry is shown.
TODAY_SCRIPT = """
(function(){
  var buttons=document.querySelectorAll('.today [data-filter]'),items=document.querySelectorAll('#plans li[data-bucket]');
  var status=document.querySelector('.today .showing'),current='all';
  Array.prototype.forEach.call(buttons,function(button){button.onclick=function(){
    var wanted=button.getAttribute('data-filter');current=wanted===current?'all':wanted;
    var parts=current.split(':'),count=0,named='';
    Array.prototype.forEach.call(items,function(li){var show=current==='all'||li.getAttribute('data-'+parts[0])===parts[1];li.hidden=!show;if(show)count++;});
    Array.prototype.forEach.call(document.querySelectorAll('#plans ul.plan'),function(ul){
      var empty=!ul.querySelector('li:not([hidden])');ul.hidden=empty;if(ul.previousElementSibling)ul.previousElementSibling.hidden=empty;});
    Array.prototype.forEach.call(buttons,function(other){
      var on=other.getAttribute('data-filter')===current;if(other.hasAttribute('aria-pressed'))other.setAttribute('aria-pressed',on?'true':'false');
      if(on&&other.hasAttribute('aria-pressed'))named=other.getAttribute('aria-label')?other.getAttribute('aria-label').split(':')[0]:other.lastElementChild.textContent;});
    status.hidden=current==='all';status.firstElementChild.textContent='Showing '+count+' for '+named+'.';
  };});
})();
"""


# One plain-language goal: the goal page reads the permitted sources first and asks only what it cannot find.
GOAL_ASK = (
    "<form method='post' action='/goal/preview' class='goal-ask'><label>What do you want to get done? "
    "<input name='goal' maxlength='400' required></label> <button type='submit'>Plan it</button></form>"
)


def today_page(link: Any, today: date, extra: str = "", step: str = "") -> bytes:
    """Today, from real records only; live evidence is re-read every five minutes while this dashboard stays open."""
    body = (
        "<p role='status'>The Core is not connected, so nothing from your records is shown.</p>" if link is None else _today_body(link, today, step) + GOAL_ASK
    )
    if link is not None:
        body += invoices_web.receipt_reply(link.fetch("/v1/invoice-monitor"))
    more = "<p class='more-links'><a href='/calendar'>Calendar</a><a href='/occasions'>Dates</a><a href='/mail'>Mail</a><a href='/history'>Past chats</a></p>"
    refreshed = datetime.now().astimezone()
    last_updated = refreshed.strftime("%Y-%m-%d %H:%M:%S %Z")
    refresh_script = """<script>
(function(){
  var started=Date.now();
  function refreshIfDue(){
    if(Date.now()-started<300000||document.visibilityState!=='visible')return;
    var draft=Array.from(document.querySelectorAll('input:not([type=hidden]),textarea')).some(function(field){return field.value.trim().length>0;});
    if(!draft)window.location.reload();
  }
  window.setInterval(refreshIfDue,60000);
  document.addEventListener('visibilitychange',refreshIfDue);
})();
</script>"""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas: Today</title><style>"
        + _CSS
        + "</style></head><body>"
        + open_shell("today")
        + f"<div class='today'><header class='page-head'>{MARK}<h1>Today</h1></header><p class='date'>{today.strftime('%A')} {today.day} {today.strftime('%B %Y')}</p>"
        + f"<p class='last-updated'>Last updated {last_updated}</p>"
        + body
        + extra
        + more
        + "</div>"
        + close_shell()
        + refresh_script
        + "</body></html>"
    ).encode()


def _back() -> str:
    return f"<p><a href='{TODAY_PATH}'>Back to Today</a></p>"


def _not_there() -> bytes:
    return _page("Source", "", f"<p role='status'>That record is not there, or is not allowed now.</p>{_back()}")


def _unanswered() -> bytes:
    return _page("Source", "", f"<p role='status'>The Core did not answer, so nothing was read for this line.</p>{_back()}")


def _record_rows(link: Any, kind: str) -> list[dict[str, Any]]:
    """The records of one kind, read again now: the newest pages only, as Today reads them."""
    rows: list[dict[str, Any]] = []
    path = f"{RECORDS}{kind}"
    for _ in range(RECORD_PAGES):
        reply = link.fetch(path)
        if reply is None:
            break
        rows += _rows(reply.get("records"))
        if not reply.get("next_cursor"):
            break
        path = f"{RECORDS}{kind}?cursor={reply['next_cursor']}"
    return rows


def _record_table(row: dict[str, Any]) -> str:
    shown = [("Title", row.get("title")), ("Record date", row.get("date")), ("Version", row.get("version")), *_fields(row).items()]
    return "<table><tbody>" + "".join(f"<tr><th scope='row'>{_e(name)}</th><td>{_e(value)}</td></tr>" for name, value in shown) + "</tbody></table>"


def _invoice_row(reply: Mapping[str, Any], ident: str) -> dict[str, Any] | None:
    """The Core's unpaid-invoice row for this source record, or None when it is not listed now."""
    return next((r for r in _rows(reply.get("items")) if r.get("kind") == "unpaid_invoice" and str(r.get("record_id")) == ident), None)


def _same_invoice(line: re.Match[str], found: Obligation) -> bool:
    """The document's own payee, currency, amount and due date are exactly the line's."""
    return (
        found.payee[:60] == line.group("payee")
        and found.currency == line.group("currency")
        and found.amount == Decimal(line.group("amount"))
        and found.due.isoformat() == line.group("due")
    )


def _locator(path: object, root: Path | None) -> str:
    """The original's place as the owner sees it: its path inside the documents folder when the folder is known, else the path the Core gave."""
    text = str(path or "")
    if root is None:
        return text
    try:
        return Path(text).relative_to(root).as_posix()
    except ValueError:
        return text


def _checked_text(link: Any, match: re.Match[str], ident: str, key: str, read: Any) -> tuple[str, str]:
    """(text, note): the text to show, or "" with why not. The text must still state the line's payee, date and amount, and the Core must still list
    the record under the same version. What the reader did not read is said in the note."""
    text, partial = (read, "") if isinstance(read, str) else (read.text, read.note)
    if not text:
        return "", f"The document cannot be read, so its text is not shown. {partial}".rstrip()
    found = extract(text)
    if found is None or not _same_invoice(match, found):
        return "", "The document has changed since this line was made, so its text is not shown."
    current = _invoice_row(link.fetch(ATTENTION) or {}, ident)  # the Core must still list this record under the same version after the read
    if current is None or str(current.get("key") or "") != key:
        return "", "The record has changed since this line was made, so its text is not shown."
    return text, f"Read just now from your document. {partial}".rstrip()


def _invoice_text(link: Any, row: dict[str, Any], document: Callable[[str, str], Any] | None, root: Path | None = None) -> tuple[str, str, str]:
    """(where the original is and its version, note, text) of the document behind one listed line. The Core names the original by its source id and
    version, never by its file name, so nested and same-named files resolve exactly. A document that cannot be read or verified says why."""
    line, ident, key = str(row.get("title") or ""), str(row.get("record_id")), str(row.get("key") or "")
    match = _INVOICE_LINE.fullmatch(line)
    if match is None or document is None:
        return "", "The line is not in the form Atlas reads, so its document is not opened from here.", ""
    source = link.post(SOURCE_FILE, {"record_id": ident, "key": key})
    if source is None or source.get("record_id") != ident:
        return "", "The source is unavailable: the Core could not confirm the exact document and version behind this line, so its text is not shown.", ""
    where = f"Original: {_locator(source.get('path'), root)}, version {str(source.get('content_sha256'))[:12]}."
    try:
        read = document(str(source.get("path")), str(source.get("content_sha256")))
    except (ValueError, OSError):
        return where, "The document is no longer in your documents folder, or cannot be read now, so its text is not shown.", ""
    text, note = _checked_text(link, match, ident, key, read)
    return where, note, text


def _invoice_source(link: Any, ident: str, document: Callable[[str, str], Any] | None, root: Path | None = None) -> bytes:
    """An unpaid invoice's line, with the text of the exact document version the Core made it from. Anything else shows the line and no text."""
    reply = link.fetch(ATTENTION)
    if reply is None:
        return _unanswered()
    row = _invoice_row(reply, ident)
    if row is None:
        return _page(
            "Source", "", f"<p role='status'>This invoice is not on Today now: its document was removed, or it no longer shows as unpaid.</p>{_back()}"
        )
    where, note, text = _invoice_text(link, row, document, root)
    body = f"<p>Built from this line: {_e(row.get('title'))}</p>" + (f"<p>{_e(where)}</p>" if where else "")
    body += f"<pre style='white-space:pre-wrap'>{_e(text)}</pre>" if text else ""
    return _page("Source", "", f"{body}<p role='status'>{_e(note)} Nothing was paid or sent.</p>{_back()}")


def _conflict_source(link: Any, first: str, second: str) -> bytes:
    """Two calendar events that overlap, each read again now, with the Core's line for the overlap. Nothing is shown when no overlap is reported now."""
    reply = link.fetch(ATTENTION)
    if reply is None:
        return _unanswered()
    key = f"conflict:{first}:{second}"
    row = next((r for r in _rows(reply.get("items")) if r.get("kind") == "calendar_conflict" and r.get("key") == key), None)
    if row is None:
        return _page("Source", "", f"<p role='status'>No overlap between these two events is reported now, so nothing is shown from them.</p>{_back()}")
    events = _record_rows(link, "calendar")
    parts = [f"<p>Built from this line: {_e(row.get('title'))}</p>"]
    for ident in (first, second):
        record = next((r for r in events if str(r.get("id")) == ident), None)
        parts.append(f"<h2>Event</h2>{_record_table(record)}" if record else "<p role='status'>This event is not in your calendar records now.</p>")
    return _page("Source", "", "".join(parts) + _back())


def today_source(link: Any, query: dict[str, list[str]], document: Callable[[str, str], Any] | None = None, root: Path | None = None) -> bytes:
    """One source behind a Today line, read again now: an unpaid invoice with its document's text, a calendar overlap with both events, or one record.

    `document` reads one original by the path and content hash the Core gave for it (its text, or its reading with what was not read); a read that
    fails says so on the page. `root` is the documents folder, so the original is shown by its place inside it."""
    kind, ident = (query.get("kind") or [""])[0], (query.get("id") or [""])[0]
    other = (query.get("with") or [""])[0]
    if link is None or not _RECORD_ID.fullmatch(ident):
        return _not_there()
    if kind == "documents":
        return _invoice_source(link, ident, document, root)
    if kind == "calendar" and _RECORD_ID.fullmatch(other):
        return _conflict_source(link, other, ident)
    if kind in COMMITMENTS or kind == "contacts":
        row = next((r for r in _record_rows(link, kind) if str(r.get("id")) == ident), None)
        if row is None:
            return _not_there()
        return _page("Source", "", f"<p>Read just now from your records.</p>{_record_table(row)}{_back()}")
    return _not_there()
