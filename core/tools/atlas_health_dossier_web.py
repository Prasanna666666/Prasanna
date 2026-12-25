"""UC-018 / SCR-03: the owner's appointment dossier: chosen readings, medication entries, calendar records and the owner's own questions, on one page.

Everything is read again from the Core for each review. Nothing is saved by Atlas and nothing is sent. The file is made only for exactly the text the
owner reviewed: if a choice or a record changed since, the new review is shown instead. A marked reading is listed with its mark and stays unless the
owner leaves it out; the dossier then says how many were left out.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

import atlas_health_history_web as history_web
from atlas_health_history_web import MARKS, SOURCES, Choice, Fetch, Post, event_day, moment, text
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS

ROUTE, DOWNLOAD = "/health/dossier", "/health/dossier/download"
PATHS = frozenset({ROUTE, DOWNLOAD})
MAX_FORM = 128 * 1024
MAX_MEASURES = 6
LISTED_READINGS = 100  # of each measure, newest first; the dossier states the full count
MAX_QUESTIONS = 2000
LISTED_CALENDAR = 40
_PAGE_CSS = """
.health .dossier{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:24px;margin:16px 0}
.health .dossier h2:first-child{margin-top:0}
.health .to-check{color:var(--warn);font-weight:650}
.health .choices label{display:flex;margin:6px 0}
.health .choices fieldset{margin:14px 0}
.health .choices input[type=checkbox]{min-height:auto;flex:none}
.health .dossier table{display:table;table-layout:auto}.health .dossier td,.health .dossier th{white-space:normal;overflow-wrap:anywhere}
"""
_FILE_CSS = "body{font:15px/1.5 system-ui,sans-serif;max-width:760px;margin:32px auto;padding:0 16px;color:#111}table{border-collapse:collapse;width:100%}th,td{text-align:left;border-bottom:1px solid #ccc;padding:5px 8px}"


def _picked(form: dict[str, str], prefix: str) -> list[str]:
    return list(dict.fromkeys(value for key, value in form.items() if key.startswith(prefix)))


def _choices(form: dict[str, str], measures: list[dict[str, Any]], today: date) -> list[Choice]:
    """One view per ticked measure, all with the same period."""
    period = {"range": [form.get("range", "all")], "first": [form.get("first", "")], "last": [form.get("last", "")]}
    known = {json.dumps([str(item["measure"]), str(item["unit"])]) for item in measures}
    wanted = [metric for metric in _picked(form, "metric") if metric in known][:MAX_MEASURES]
    views = [history_web.choose({**period, "metric": [metric]}, measures, today) for metric in wanted]
    return [view for view in views if view is not None]


def _measure_part(history: dict[str, Any], choice: Choice, left_out: set[str]) -> str:
    readings = history["readings"]
    newest = readings[::-1][:LISTED_READINGS]
    kept = [row for row in newest if row["record_id"] not in left_out]
    title = f"<h2>{text(choice.measure)}</h2>"
    if not readings:
        return f"{title}<p>No readings in this period.</p>"
    dropped = len(newest) - len(kept)
    facts = f"{history['total']} {'reading' if history['total'] == 1 else 'readings'} in this period."
    if history["total"] > len(newest):
        facts += f" The newest {len(newest)} are considered here."
    if dropped:
        facts += f" {dropped} left out by me."
    if history_web.coverage_words(history):
        facts += f" {history_web.coverage_words(history)}"
    comparison = history_web.change(history, choice.measure, choice.unit).partition(" First and latest reading")[0]
    trend = history.get("trend") or {}
    ends = {trend[end]["record_id"] for end in ("first", "latest") if end in trend}  # the readings the comparison rests on, wherever they are
    compared = "" if ends & left_out else f"<p>{text(comparison)}</p>"  # a comparison never rests on a reading the owner left out
    rows = "".join(
        f"<tr><td>{moment(row['observed_at'])}</td><td>{text(row['value'])} {text(choice.unit)}</td><td>{text(row['basis'])}</td>"
        f"<td>{text(SOURCES.get(row.get('source', ''), 'not named'))}</td><td>{text(MARKS[row['quality']][0]) if 'quality' in row else ''}</td></tr>"
        for row in kept
    )
    table = (
        f"<table><thead><tr><th>Recorded</th><th>Exact value</th><th>Basis</th><th>Source</th><th>Check</th></tr></thead><tbody>{rows}</tbody></table>"
        if kept
        else ""
    )
    return f"{title}<p>{facts}</p>{compared}{table}"


def _document(parts: list[tuple[Choice, dict[str, Any]]], form: dict[str, str], medicines: list[dict[str, Any]], events: list[dict[str, Any]]) -> str:
    """The dossier itself: the same text in the review and in the file."""
    view = parts[0][0] if parts else None
    period = f"{view.first or 'the first record'} to {view.last or 'the latest record'}" if view and (view.first or view.last) else "all recorded dates"
    left_out = set(_picked(form, "leave_"))
    out = f"<p>Prepared from my own records in Atlas. Period: {text(period)}. These are recorded facts, not a diagnosis or advice.</p>"
    questions = form.get("questions", "").strip()[:MAX_QUESTIONS]
    if questions:
        out += "<h2>What I want to ask</h2>" + "".join(f"<p>{text(line)}</p>" for line in questions.splitlines() if line.strip())
    if events:
        lines = "".join(
            f"<li>{text(event_day(row))}: {text(row.get('title') or 'Untitled')}{', ' + text(place) if (place := (row.get('fields') or {}).get('location')) else ''}</li>"
            for row in events
        )
        out += f"<h2>Appointments</h2><ul>{lines}</ul>"
    out += "".join(_measure_part(history, choice, left_out) for choice, history in parts)
    if medicines:
        lines = "".join(
            f"<li>{text(row['recorded_at'][:10])}: {text(row['name'])}{', ' + text(row['note']) if row.get('note') else ''}</li>" for row in medicines
        )
        out += f"<h2>Medication entries, as I wrote them</h2><ul>{lines}</ul>"
    return out


def _box(name: str, value: str, label: str, on: bool) -> str:
    return f"<label><input type='checkbox' name='{name}' value='{text(value)}'{' checked' if on else ''}> {label}</label>"


def _form(
    form: dict[str, str],
    measures: list[dict[str, Any]],
    parts: list[tuple[Choice, dict[str, Any]]],
    entries: list[dict[str, Any]],
    calendar: tuple[list[dict[str, Any]], bool] | None,
    digest: str,
) -> str:
    chosen = set(_picked(form, "metric"))
    pairs = [(json.dumps([str(item["measure"]), str(item["unit"])]), f"{text(item['measure'])}, {text(item['unit'])}") for item in measures]
    boxes = "".join(_box(f"metric{index}", metric, label, metric in chosen) for index, (metric, label) in enumerate(pairs))
    spans = "".join(
        f"<option value='{key}'{' selected' if form.get('range', 'all') == key else ''}>{label}</option>"
        for key, label in [*((key, label) for key, label, _days in history_web.RANGES), ("custom", "The dates below")]
    )
    picked = set(_picked(form, "med_"))
    medicines = "".join(
        _box(f"med_{index}", row["id"], f"{text(row['recorded_at'][:10])}: {text(row['name'])}", row["id"] in picked) for index, row in enumerate(entries)
    )
    kept = set(_picked(form, "cal_"))
    words = form.get("find", "").casefold()
    listed = [row for row in (calendar or ([], True))[0] if str(row["id"]) in kept or words in f"{row.get('title', '')}".casefold()]
    listed.sort(key=lambda row: (str(row["id"]) not in kept, event_day(row)))
    events = "".join(
        _box(f"cal_{index}", str(row["id"]), f"{text(event_day(row))}: {text(row.get('title') or 'Untitled')}", str(row["id"]) in kept)
        for index, row in enumerate(listed[:LISTED_CALENDAR])
    )
    more = f"<p class='note'>{len(listed) - LISTED_CALENDAR} more. Search to narrow them.</p>" if len(listed) > LISTED_CALENDAR else ""
    left_out = set(_picked(form, "leave_"))
    readings = ""
    for number, (choice, history) in enumerate(parts):
        rows = "".join(
            _box(
                f"leave_{number}_{index}",
                row["record_id"],
                f"{moment(row['observed_at'])}: {text(row['value'])} {text(choice.unit)}"
                + (f" <span class='to-check'>{text(MARKS[row['quality']][0])}</span>" if "quality" in row else ""),
                row["record_id"] in left_out,
            )
            for index, row in enumerate(history["readings"][::-1][:LISTED_READINGS])
        )
        readings += f"<details class='fold'><summary>Leave out readings of {text(choice.measure)}</summary>{rows}</details>" if rows else ""
    save = (
        f"<input type='hidden' name='digest' value='{digest}'><label><input type='checkbox' name='reviewed' value='yes'> I have read the dossier above and it says what I want</label>"
        f"<p><button type='submit' formaction='{DOWNLOAD}'>Save the reviewed dossier</button></p>"
        if digest
        else ""
    )
    return (
        f"<form class='choices' method='post' action='{ROUTE}'><h2>What goes in</h2><fieldset><legend>Measures, up to {MAX_MEASURES}</legend>{boxes}</fieldset>"
        f"<label>Period <select name='range'>{spans}</select></label> <label>From <input type='date' name='first' value='{text(form.get('first', ''))}'></label> "
        f"<label>To <input type='date' name='last' value='{text(form.get('last', ''))}'></label>{readings}"
        f"<fieldset><legend>Medication entries</legend>{medicines or '<p>None recorded.</p>'}</fieldset>"
        f"<fieldset><legend>Appointments from your calendar</legend><label>Search your calendar <input name='find' maxlength='80' value='{text(form.get('find', ''))}'></label>"
        f"{events or '<p>No calendar records match, or your calendar could not be read.</p>'}{more}</fieldset>"
        f"<label>What you want to ask <textarea name='questions' rows='4' maxlength='{MAX_QUESTIONS}'>{text(form.get('questions', ''))}</textarea></label>"
        f"<p><button type='submit'>{'Update the review' if digest else 'Review the dossier'}</button></p>{save}</form>"
    )


def _page(body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Appointment dossier</title><style>{_CSS}{_PAGE_CSS}</style></head><body>{open_shell('health')}<div class='health'><h1>Appointment dossier</h1>"
        f"<p><a href='/health'>Back to Health</a></p>{body}</div>{close_shell()}</body></html>"
    ).encode()


def from_query(query: dict[str, list[str]]) -> dict[str, str]:
    """The Health page's view as a first form: its measure and period ticked, nothing else."""
    names = {"metric": "metric0", "range": "range", "first": "first", "last": "last", "find": "find"}
    return {target: query[name][0][:400] for name, target in names.items() if query.get(name)}


def respond(path: str, form: dict[str, str], summary: dict[str, Any] | None, fetch: Fetch, post: Post | None, today: date) -> tuple[bytes, dict[str, str]]:
    """The page or the file, and its extra headers. Nothing is stored, and no reading is changed."""
    if summary is None or post is None or summary.get("state") not in {"ready", "empty"}:
        return _page(
            empty_state(
                "Health records are not available",
                "Atlas is not connected, or your permission for health records is off. Nothing was read.",
                "/consent",
                "Check permissions",
            )
        ), {}
    measures = summary["measures"]
    parts, unread = [], False
    for choice in _choices(form, measures, today):
        history = history_web.read(post, choice, pages=1)
        if history is None or history["state"] not in {"ready", "empty"}:
            unread = True
        else:
            parts.append((choice, history))
    log = fetch(history_web.MEDICATIONS)
    entries = (log or {}).get("entries", [])
    calendar = history_web.calendar_records(fetch)
    wanted_medicines, wanted_events = set(_picked(form, "med_")), set(_picked(form, "cal_"))
    medicines = [row for row in entries if row["id"] in wanted_medicines]
    events = [row for row in (calendar or ([], True))[0] if str(row["id"]) in wanted_events]
    unread = unread or len(medicines) < len(wanted_medicines) or len(events) < len(wanted_events)
    chosen = bool(parts or medicines or events)
    document = _document(parts, form, medicines, events) if chosen else ""
    digest = hashlib.sha256(document.encode()).hexdigest() if chosen and not unread else ""
    notice = "Something you chose could not be read, so the dossier cannot be saved yet. Update the review." if unread else ""
    if not notice and parts and parts[0][0].notice:
        notice = parts[0][0].notice
    if path == DOWNLOAD and digest:
        if form.get("digest") != digest:
            notice = "Your choices or records changed since you read the dossier. This is the new version; read it before you save it."
        elif form.get("reviewed") != "yes":
            notice = "Tick that you have read the dossier before you save it."
        else:
            file = (
                f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Appointment dossier</title><style>{_FILE_CSS}</style></head>"
                f"<body><h1>Appointment dossier</h1>{document}</body></html>"
            )
            return file.encode(), {"Content-Disposition": f'attachment; filename="appointment-dossier-{today.isoformat()}.html"'}
    shown = f"<p class='notice' role='status'>{notice}</p>" if notice else ""
    review = (
        f"<article class='dossier' aria-label='The dossier'>{document}</article>"
        if chosen
        else "<p>Choose what to take to your appointment, then read it through before you save it.</p>"
    )
    return _page(
        f"{shown}{review}{_form(form, measures, parts, entries, calendar, digest)}<p class='note'>Atlas does not keep or send the dossier. The file is saved by your browser.</p>"
    ), {}
