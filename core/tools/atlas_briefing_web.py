"""The website's daily briefing panel (UC-014, UC-029, EXP-01), notifications (UC-L25) and watched sources (UC-038).

Every page reads and changes state only through the Core's signed owner routes; no source is read and no figure is computed here. A notification's suggested action
is shown as a link to a local page for the owner to look at: nothing on these pages runs an action. Everything shown is escaped.
"""

from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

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
    "deadline": ("Deadline", ""),
    "event": ("Event", "/calendar"),
    "trip": ("Trip", "/travel"),
    "unusual_expense": ("Unusual expense", "/finance"),
    "bill_due": ("Planned bill", "/finance"),
    "priority_message": ("Priority mail", "/mail"),
    "weather_report": ("Weather", ""),
    "trip_update": ("Travel update", "/travel"),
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
}
# A page to look at, never a run: by the suggested action's area, else by the notification's kind (the watcher round keeps no action name).
# Storage opens the storage card on Settings; a possible duplicate opens a page of its own that shows the two records.
_REVIEW_PAGES = {"calendar": "/calendar", "finance": "/finance"}
_REVIEW_KINDS = {
    "briefing_ready": "/home",
    "source_changed": "/watchers",
    "calendar_conflict": "/calendar",
    "unusual_transaction": "/finance",
    "bill_due": "/finance",
    "storage_pressure": "/settings",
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
        "see the <a href='/finance'>Finance page</a>.</small></p><p><a href='/notifications'>Back to notifications</a></p>"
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
    facts = (
        f"<p>State: {_e(shown)}. Cadence: every {_e(row.get('cadence_minutes'))} minutes. "
        f"Budget: {_e(row.get('polls_today'))} of {_e(row.get('daily_budget'))} reads used today.</p>"
        f"<p>Next read: {_e(row.get('next_poll_at') or 'none planned')}. Last read: {_e(row.get('last_poll_at') or 'none')}. "
        f"Changes seen: {_e(row.get('changes_seen'))}. Last change: {_e(row.get('last_change_at') or 'none')}.</p>"
    )
    if state == "stopped":
        return f"<h2>{_e(_source_name(key))}</h2>{facts}"
    paused = state == "paused"
    controls = _button("/watchers/settings", "Resume" if paused else "Pause", watcher_id=key, paused="no" if paused else "yes")
    controls += (
        "<form method='post' action='/watchers/settings'>"
        f"<input type='hidden' name='watcher_id' value='{_e(key)}'>"
        f"<label>Every <input type='number' name='cadence_minutes' min='1' max='1440' value='{_e(row.get('cadence_minutes'))}' required> minutes</label> "
        f"<label>At most <input type='number' name='daily_budget' min='1' max='1440' value='{_e(row.get('daily_budget'))}' required> reads a day</label> "
        "<button type='submit'>Save</button></form>"
    )
    if "prepare_review" in row:  # PRD-4-03: offered only where the Core can draft a review; off until the owner turns it on
        on = row["prepare_review"] is True
        controls += (
            f"<p>Review drafts are {'on' if on else 'off'}: when records change, Atlas prepares at most one review a day on this computer, citing "
            "the changed records. It sends and changes nothing. <a href='/history'>Reviews are listed under Past questions</a>.</p>"
        ) + _button("/watchers/settings", "Turn off review drafts" if on else "Turn on review drafts", watcher_id=key, prepare_review="no" if on else "yes")
    if not key.startswith(_EXTERNAL):
        controls += (
            "<form method='post' action='/watchers/disconnect'>"
            f"<input type='hidden' name='watcher_id' value='{_e(key)}'>"
            "<label><input type='checkbox' name='confirm' value='yes' required> Stop Atlas reading this source</label> "
            "<button type='submit'>Disconnect</button></form>"
        )
    return f"<h2>{_e(_source_name(key))}</h2>{facts}{controls}"


def watchers_page(link: Any, notice: str = "") -> bytes:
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
    return _page("Watched sources", notice, note + body)


def _change_watcher(form: dict[str, str], link: Any) -> str:
    body: dict[str, Any] = {"watcher_id": form.get("watcher_id", "")}
    if form.get("paused") in ("yes", "no"):
        body["paused"] = form["paused"] == "yes"
    if form.get("prepare_review") in ("yes", "no"):
        body["prepare_review"] = form["prepare_review"] == "yes"
    for key in ("cadence_minutes", "daily_budget"):
        if key in form:
            if not re.fullmatch(r"[0-9]{1,4}", form[key]):
                return "Not saved: enter whole numbers."
            body[key] = int(form[key])
    return "Saved." if link.post(f"{WATCHERS}/settings", body) is not None else "Not saved: the Core refused it."


# ---- the routes --------------------------------------------------------------------------------------------------------------------------------------
def get(path: str, query: dict[str, list[str]], link: Any) -> bytes:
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
    return watchers_page(link, _disconnect(form, link) if path == "/watchers/disconnect" else _change_watcher(form, link))
