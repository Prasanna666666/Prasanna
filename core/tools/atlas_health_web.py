"""The Health screen of the local website (SCR-01): the Core's owner health summary as latest-value cards, a first-to-latest chart and the figures.

The website never opens the health store. It asks the Core, through `fetch`, for `/v1/health/summary` (signed, enrolled owner client);
the Core applies the owner's grant and returns only counts, exact values and dates. Everything shown is escaped.
With no Core connection the page says so and nothing else happens.

The summary names at most two dated readings per measure (the first and the latest), so a chart joins only those two and says so; nothing in between is drawn
as if it were known. With the readings themselves (`history`, from `atlas_health_history_web`), the page shows every reading of the chosen measure instead.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import Any

import atlas_cache_box
from atlas_finance_web import ask_form, stored_picker
from atlas_health_history_web import CSS as _HISTORY_CSS
from atlas_health_history_web import Choice, Post
from atlas_health_history_web import read as read_history
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core.health_history import (
    GOAL_DAYS,
    GOAL_DIRECTIONS,
    GOAL_KINDS,
    can_total,
    goal_progress,
    goal_target,
    limits_for,
    quality_mark,
)

Fetch = Callable[[str], dict[str, Any] | None]  # path -> the Core's JSON reply, or None when the Core cannot answer

GOAL_ADD, GOAL_REMOVE = "/health/goals/add", "/health/goals/remove"
GOAL_PATHS = frozenset({GOAL_ADD, GOAL_REMOVE})
GOALS_FILE = ".atlas-health-goals.json"  # sealed with the website's Keychain key; a dot name, so no document search reads it
MAX_GOALS = 12
GOAL_PAGES = 8  # pages of 500 readings read for one goal
_DIRECTION_WORDS = {"at_least": "at least", "at_most": "at most"}
_KIND_WORDS = {"latest": "latest reading", "daily": "each day's total"}
GOAL_WORDS = {
    "saved": "Goal saved.",
    "removed": "Goal removed.",
    "invalid": "Nothing was saved. Choose a measure you record and a positive target number.",
    "not_summed": "Nothing was saved. Readings of this measure cannot be added up over a day, so use the latest reading.",
    "full": f"Nothing was saved. There are already {MAX_GOALS} goals.",
    "locked": "Nothing was saved. The website's Keychain key is not available, so goals cannot be stored.",
    "unreadable": "Nothing was changed. The saved goals could not be read with this computer's key.",
    "denied": "Nothing was saved. Your health records are not readable now.",
}

NOT_CONNECTED = empty_state(
    "Health is not connected",
    "Health records are shown only through the running Core, which checks your permission. An exported copy cannot see a withdrawn permission, so it is not shown. Check Privacy and sources, or close Atlas and start it again.",
    "/home",
    "Back to home",
)
_STATES = {"ready": "Ready", "empty": "No readings yet", "denied": "Not allowed by your health grant"}


_LONG_VALUE = 9  # characters; a longer exact value is set smaller so that it stays whole where it can
_HEADS = ("Measure", "Unit", "Count", "Latest", "Min", "Max", "Average", "Basis", "Trend")
_HEALTH_CSS = (
    """
.health .status,.health .note,.health .meta{color:var(--muted);font-size:.88rem}
.health .metrics{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,280px),1fr));gap:16px;margin:16px 0;align-items:start}
.health .metric h2{margin:0;font-size:1.1rem}
.health .latest{margin:6px 0 0;line-height:1.1}
.health .latest strong{font-size:2.6rem;font-variant-numeric:tabular-nums}
.health .latest.long strong{font-size:1.3rem;overflow-wrap:anywhere}
.health .latest span{color:var(--muted);font-weight:650}
.health .spark{display:block;width:100%;height:auto;margin-top:12px;overflow:visible}
.health .spark .axis{stroke:var(--line);stroke-width:1}
.health .spark .join{stroke:var(--accent);stroke-width:2.5;stroke-dasharray:6 5;stroke-linecap:round}
.health .spark .dot{fill:var(--accent);stroke:var(--surface);stroke-width:2}
.health .spark .hit{fill:transparent}
.health .spark a:hover .hit,.health .spark a:focus-visible .hit{fill:var(--accent-soft)}
.health .pick{border:1px solid var(--line);border-radius:var(--radius-s);padding:4px 12px;margin:6px 0}
.health .pick[open]{border-color:var(--accent);background:var(--accent-soft)}
.health .pick summary{color:var(--ink);min-height:36px}
.health .fold{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:8px 16px;margin:14px 0}
.health .fold form label{display:flex;flex-direction:column;gap:4px;flex:1 1 200px}
.health .fold form label:has(input[type=checkbox]){flex-direction:row;align-items:center;flex-basis:100%}
.health input[type=checkbox]{min-height:auto}
.health .fold input:not([type=checkbox]),.health .fold select,.health .fold textarea{width:100%;min-width:0}
.health table{display:table;table-layout:auto}
.health th,.health td{white-space:normal;overflow-wrap:anywhere}
@container (max-width:900px){
.health table,.health tbody,.health tr,.health td{display:block;width:100%}
.health thead{display:none}
.health tr{border-bottom:1px solid var(--line);padding:6px 0}
.health td{border:0;padding:3px 12px}
.health td:empty{display:none}
"""
    + "".join(f".health .figures td:nth-child({n})::before{{content:'{head}: ';color:var(--muted)}}" for n, head in enumerate(_HEADS, 1))
    + "}\n"
)


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _from(latest: dict[str, Any]) -> str:
    """The source the reading came from (for example an exported CSV), when the Core names one."""
    return f", from {_text(latest['source'])}" if latest.get("source") else ""


_NOT_WRITABLE = "<p>Import and entry are not available on this site yet. Your records stay as they are.</p>"


def _trend(item: dict[str, Any]) -> str:
    """UC-018: the change between the first and latest reading of one unit, as the Core computed it. An ambiguous or single-day series is stated, never compared."""
    trend = item.get("trend") or {}
    state = trend.get("state")
    if state == "recorded_change":
        first = trend["first"]
        known = limits_for(str(item["measure"]), str(item["unit"]))
        if any(quality_mark(known, Decimal(str(end["value"])), None) for end in (first, item["latest"])):
            return "Not compared: the first or latest reading is not a possible value and needs checking."
        from_source = f", from {_text(first['source'])}" if first.get("source") else ""
        return (
            f"Change since {_text(first['date'])} ({_text(first['basis'])}{from_source}): "
            f"{_text(trend['change'])} {_text(item['unit'])}; latest {_text(item['latest']['basis'])}."
        )
    if state == "ambiguous":
        return "Not compared: readings on an end date disagree."
    if state == "insufficient_dates":
        return "Not compared: not enough distinct dates yet."
    return "No trend."


def _bases(item: dict[str, Any]) -> str:
    """How many readings were measured, estimated or unlabelled. The Core sends counts; a plain list of names is shown as it is."""
    bases = item.get("bases", [])
    if isinstance(bases, dict):
        return ", ".join(f"{_text(name)} {_text(count)}" for name, count in bases.items() if count)
    return ", ".join(_text(b) for b in bases)


def _measure_row(item: dict[str, Any]) -> str:
    latest = item["latest"]
    rounded = " (rounded)" if item.get("average_is_rounded") else ""
    return (
        "<tr>"
        f"<td>{_text(item['measure'])}</td><td>{_text(item['unit'])}</td><td>{_text(item['count'])}</td>"
        f"<td>{_text(latest['date'])}: {_text(latest['value'])} ({_text(latest['basis'])}{_from(latest)})</td>"
        f"<td>{_text(item['minimum'])}</td><td>{_text(item['maximum'])}</td><td>{_text(item['average'])}{rounded}</td>"
        f"<td>{_bases(item)}</td><td>{_trend(item)}</td></tr>"
    )


def _height(value: object, low: float, high: float) -> float:
    """A reading's vertical place between the measure's recorded minimum (bottom) and maximum (top). Pixels only, never a shown figure."""
    share = 0.5 if high <= low else (float(str(value)) - low) / (high - low)
    return round(78 - min(max(share, 0.0), 1.0) * 56, 1)


def _chart(item: dict[str, Any], key: str) -> str:
    """The first and latest reading as two selectable points. Drawn only when the Core states a recorded change between them."""
    trend = item.get("trend") or {}
    if trend.get("state") != "recorded_change":
        return ""
    first, latest = trend["first"], item["latest"]
    try:
        low, high = float(str(item["minimum"])), float(str(item["maximum"]))
        ends = (("first", "First", first, 16, _height(first["value"], low, high)), ("latest", "Latest", latest, 304, _height(latest["value"], low, high)))
    except (KeyError, ValueError):
        return ""
    name = f"{item['measure']} from {first['value']} {item['unit']} on {first['date']} to {latest['value']} {item['unit']} on {latest['date']}"
    points = "".join(
        f"<a href='#{key}-{end}' aria-label='{_text(label)} reading {_text(reading['date'])}: {_text(reading['value'])} {_text(item['unit'])}'>"
        f"<circle class='hit' cx='{x}' cy='{y}' r='16'/><circle class='dot' cx='{x}' cy='{y}' r='6'/></a>"
        for end, label, reading, x, y in ends
    )
    line = f"<line class='join' x1='16' y1='{ends[0][4]}' x2='304' y2='{ends[1][4]}'/>"
    picks = "".join(
        f"<details name='{key}' class='pick'><summary><span>{label} · {_text(reading['date'])}</span> <strong>{_text(reading['value'])} {_text(item['unit'])}</strong></summary>"
        f"<p id='{key}-{end}'>{_text(reading['value'])} {_text(item['unit'])} on {_text(reading['date'])}. Basis: {_text(reading['basis'])}. "
        f"Source: {_text(reading.get('source') or 'not named')}.</p></details>"
        for end, label, reading, _x, _y in ends
    )
    between = item.get("count", 2) - 2
    gap = f" {_text(between)} other recorded readings are counted below but not plotted." if isinstance(between, int) and between > 0 else ""
    return (
        f"<svg class='spark' viewBox='0 0 320 100' role='group' aria-label='{_text(name)}'>"
        f"<line class='axis' x1='0' y1='92' x2='320' y2='92'/>{line}{points}</svg>"
        f"<p class='note'>Dashed line joins the first and latest reading only.{gap}</p>{picks}"
    )


def _card(item: dict[str, Any], index: int) -> str:
    latest = item["latest"]
    source = f"Source: {_text(latest['source'])}" if latest.get("source") else "Source not named"
    chart = _chart(item, f"m{index}")
    change = f"<p class='change'>{_trend(item)}</p>"
    return (
        "<article class='card metric'>"
        f"<h2>{_text(item['measure'])}</h2>"
        f"<p class='latest{' long' if len(str(latest['value'])) > _LONG_VALUE else ''}'><strong>{_text(latest['value'])}</strong> <span>{_text(item['unit'])}</span></p>"
        f"<p class='meta'>{_text(latest['date'])} · {_text(latest['basis'])} · {source}</p>"
        f"{chart}{change}"
        f"<p class='note'>{_text(item['count'])} {'reading' if item['count'] == 1 else 'readings'} · lowest {_text(item['minimum'])} · highest {_text(item['maximum'])} · "
        f"average {_text(item['average'])}{' (rounded)' if item.get('average_is_rounded') else ''} {_text(item['unit'])}</p>"
        "</article>"
    )


def _measures(measures: list[dict[str, Any]]) -> str:
    if not measures:
        return ""
    cards = "".join(_card(item, index) for index, item in enumerate(measures))
    return f"<div class='metrics'>{cards}</div>{_figures(measures)}"


def _figures(measures: list[dict[str, Any]]) -> str:
    if not measures:
        return ""
    rows = "".join(_measure_row(item) for item in measures)
    heads = "".join(f"<th>{head}</th>" for head in _HEADS)
    return f"<details class='fold'><summary>All figures as a table</summary><table class='figures'><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table></details>"


def _medications(log: dict[str, Any], writable: bool) -> str:
    """UC-018: the owner's own medication entries, newest first. Owner's words only: no prescription, schedule or advice."""
    entries = log.get("entries", [])
    if not entries:
        rows = "<p>No medication entries.</p>"
    else:
        items = []
        for entry in entries:
            note = f"<br>{_text(entry['note'])}" if entry.get("note") else ""
            remove = (
                "<form method='post' action='/health/medication-log/remove'>"
                f"<input type='hidden' name='id' value='{_text(entry['id'])}'><button type='submit'>Remove</button></form>"
                if writable
                else ""
            )
            items.append(f"<tr><td>{_text(entry['recorded_at'])}</td><td>{_text(entry['name'])}{note}</td><td>{remove}</td></tr>")
        more = "<p>Older entries are not shown on this page.</p>" if log.get("has_earlier") else ""
        rows = f"<table class='meds'><thead><tr><th>Recorded</th><th>Name and note</th><th></th></tr></thead><tbody>{''.join(items)}</tbody></table>{more}"
    return f"<section><h2>Medication log</h2><p>The owner's own entries, as the owner wrote them. Not a prescription, schedule or advice.</p>{rows}</section>"


def _receipt(receipt: dict[str, Any]) -> str:
    """HLT-02 reconciliation: what the Core saved, what was already there, and why rows were skipped. Only counts and closed codes are shown."""
    if "status" in receipt:
        text = {"saved": "Reading saved.", "already_saved": "Reading already saved."}.get(receipt["status"], "Reading not confirmed.")
        return f"<p class='receipt'>{_text(text)}</p>"
    omitted = receipt.get("omitted", {})
    reasons = (
        f" Skipped reasons: outside the chosen dates {_text(omitted.get('outside_period', 0))}; "
        f"unsupported measure {_text(omitted.get('unsupported', 0))}; unreadable {_text(omitted.get('unreadable', 0))}."
        if "omitted" in receipt
        else ""
    )
    return (
        f"<p class='receipt'>Imported {_text(receipt.get('imported', 0))}. Already saved {_text(receipt.get('duplicates', 0))}. "
        f"Skipped {_text(receipt.get('skipped', 0))}.{reasons}</p>"
    )


def _forms() -> str:
    """HLT-02 import and entry. Each form posts to a site route; the site decides whether the Core route is reachable."""
    return (
        "<details class='fold'><summary>Add or import readings and medication entries</summary>"
        "<form method='post' action='/health/import-csv' enctype='multipart/form-data'>"
        "<label>Readings CSV <input type='file' name='file' accept='.csv,text/csv'></label> <button type='submit'>Import CSV</button></form>"
        "<form method='post' action='/health/import/apple-export'>"
        "<label>Apple Health export path <input name='path' required></label> "
        "<label>From <input type='date' name='first' required></label> <label>To <input type='date' name='last' required></label> "
        "<button type='submit'>Import export</button></form>"
        "<form method='post' action='/health/readings'>"
        "<label>Observed at <input name='observed_at' required></label> <label>Measure <input name='measure' required></label> "
        "<label>Unit <input name='unit' required></label> <label>Value <input name='value' required inputmode='decimal'></label> "
        "<label>Basis <select name='basis'><option>measured</option><option>estimated</option></select></label> "
        "<button type='submit'>Save reading</button></form>"
        "<form method='post' action='/health/medication-log'>"
        "<label>Name <input name='name' required></label> <label>Recorded at <input name='recorded_at' required></label> "
        "<label>Note <input name='note'></label> <button type='submit'>Save entry</button></form>"
        "</details>"
    )


def _stored_choices(summary: dict[str, Any], medications: dict[str, Any] | None) -> list[tuple[str, str]]:
    """The stored rows the Core names with an id: the latest reading of each measure and the medication entries shown on this page."""
    choices = [
        (item["latest_record_id"], f"{item['latest']['date']} {item['measure']} {item['latest']['value']} {item['unit']}{_source(item['latest'])}")
        for item in summary.get("measures", [])
        if item.get("latest_record_id")
    ]
    entries = (medications or {}).get("entries", [])
    return choices + [(entry["id"], f"{entry['recorded_at']} medication entry {entry['name']}") for entry in entries]


def _source(latest: dict[str, Any]) -> str:
    return f", from {latest['source']}" if latest.get("source") else ""


def load_goals(docs: Path) -> list[dict[str, str]] | None:
    """The owner's saved goals; None when they cannot be read (no key, or a damaged file), so that file is never overwritten."""
    path = docs / GOALS_FILE
    if atlas_cache_box.locked():
        return None
    if not path.exists():
        return []
    rows = atlas_cache_box.load_json(path, GOALS_FILE)
    fields = {"id", "measure", "unit", "kind", "direction", "target", "set_on"}
    if not isinstance(rows, list):
        return None
    good = all(
        isinstance(row, dict)
        and set(row) == fields
        and all(isinstance(value, str) for value in row.values())
        and row["kind"] in GOAL_KINDS
        and row["direction"] in GOAL_DIRECTIONS
        and goal_target(row["target"]) is not None
        for row in rows
    )
    return rows if good else None


def _new_goal(form: dict[str, str], summary: dict[str, Any], today: date) -> dict[str, str] | str:
    """The goal one form describes, or the key of GOAL_WORDS that says why not."""
    try:
        measure, unit = json.loads(form.get("metric", ""))
    except (ValueError, TypeError):
        return "invalid"
    known = {(str(item["measure"]), str(item["unit"])) for item in summary.get("measures", [])}
    target = goal_target(form.get("target", ""))
    kind, direction = form.get("kind", ""), form.get("direction", "")
    if (measure, unit) not in known or target is None or kind not in GOAL_KINDS or direction not in GOAL_DIRECTIONS:
        return "invalid"
    if kind == "daily" and not can_total(measure, unit):
        return "not_summed"
    goal = {"id": secrets.token_hex(8), "measure": measure, "unit": unit, "kind": kind, "direction": direction}
    return {**goal, "target": format(target, "f"), "set_on": today.isoformat()}


def change_goal(path: str, form: dict[str, str], docs: Path, summary: dict[str, Any] | None, today: date) -> str:
    """Save or remove one goal, returning a key of GOAL_WORDS. A goal is set only for a measure and unit the Core's summary holds now."""
    goals = load_goals(docs)
    refused = None
    if summary is None or summary.get("state") not in {"ready", "empty"}:
        refused = "denied"
    elif goals is None:
        refused = "locked" if atlas_cache_box.locked() else "unreadable"
    if refused is not None:
        return refused
    if path == GOAL_REMOVE:
        atlas_cache_box.save_json(docs / GOALS_FILE, GOALS_FILE, [goal for goal in goals if goal["id"] != form.get("id")])
        return "removed"
    goal = _new_goal(form, summary, today)
    if isinstance(goal, str) or len(goals) >= MAX_GOALS:
        return goal if isinstance(goal, str) else "full"
    atlas_cache_box.save_json(docs / GOALS_FILE, GOALS_FILE, [*goals, goal])
    return "saved"


def _goal_body(goal: dict[str, str], post: Post | None, today: date) -> str:
    """Read the goal's readings through the signed, granted history route and say how far they are from the target."""
    daily = goal["kind"] == "daily"
    first = (today - timedelta(days=GOAL_DAYS - 1)).isoformat() if daily else ""
    choice = Choice(goal["measure"], goal["unit"], "custom" if daily else "all", first, today.isoformat() if daily else "")
    history = read_history(post, choice, GOAL_PAGES)
    if history is None or history.get("state") not in {"ready", "empty"}:
        return "<p>Progress was not read just now.</p>"
    progress = goal_progress(goal, history.get("readings", []), today, complete=not history.get("next_cursor"))
    unit = _text(goal["unit"])
    left = f" <small>Readings that need checking, left out: {progress['left_out']}.</small>" if progress["left_out"] else ""
    if progress["state"] == "no_readings":
        period = f" in the last {GOAL_DAYS} days" if daily else ""
        return f"<p>No readings to compare{period}.{left}</p>"
    if daily:
        rows = "".join(
            f"<li>{_text(row['date'])}: "
            + ("no reading" if row["total"] is None else f"{_text(row['total'])} {unit}, {'target met' if row['met'] else 'target not met'}")
            + "</li>"
            for row in progress["days"]
        )
        short = " Some readings for these days were not read." if history.get("next_cursor") else ""
        return (
            f"<p><strong>{progress['met_days']} of {progress['recorded']}</strong> recorded days met, in the last {GOAL_DAYS} days.{left}{short}</p>"
            f"<progress max='{GOAL_DAYS}' value='{progress['met_days']}' aria-label='Days met'></progress><ul>{rows}</ul>"
            "<p class='note'>A day's total adds every reading of that day. Two devices recording the same activity are both counted.</p>"
        )
    said = f"<p>Latest {_text(progress['latest'])} {unit} on {_text(progress['latest_date'])}: <strong>"
    said += "target met</strong>." if progress["met"] else f"{_text(progress['remaining'])} {unit} to go</strong>."
    if progress["start"] is None:
        said += " The starting reading was not read, so no share of the way is shown."
    else:
        said += f" Starting reading {_text(progress['start'])} {unit} on {_text(progress['start_date'])}; change {_text(progress['change'])} {unit}."
    bar = ""
    if "percent" in progress:
        said += f" {progress['percent']}% of the way."
        bar = f"<progress max='100' value='{progress['percent']}' aria-label='Share of the way to the target'></progress>"
    return f"{said}{left}</p>{bar}"


def goals_section(docs: Path, summary: dict[str, Any] | None, post: Post | None, today: date, said: str = "") -> str:
    """SCR-03: the owner's nutrition and fitness goals, each with progress from their stored readings. Empty without a readable summary."""
    if summary is None or summary.get("state") not in {"ready", "empty"}:
        return ""
    head = "<section class='card' id='goals'><h2>Nutrition and fitness goals</h2>"
    notice = f"<p class='notice' role='status'>{GOAL_WORDS[said]}</p>" if said in GOAL_WORDS else ""
    goals = load_goals(docs)
    if goals is None:
        return f"{head}{notice}<p>Goals are not available: the website's Keychain key cannot read them on this computer.</p></section>"
    rows = "".join(
        f"<article class='goal'><h3>{_text(goal['measure'])}: {_KIND_WORDS[goal['kind']]} {_DIRECTION_WORDS[goal['direction']]} "
        f"{_text(goal['target'])} {_text(goal['unit'])}</h3><p class='meta'>Set on {_text(goal['set_on'])}.</p>{_goal_body(goal, post, today)}"
        f"<form method='post' action='{GOAL_REMOVE}'><input type='hidden' name='id' value='{_text(goal['id'])}'><button type='submit'>Remove goal</button></form></article>"
        for goal in goals
    )
    options = "".join(
        f"<option value='{_text(json.dumps([item['measure'], item['unit']]))}'>{_text(item['measure'])} ({_text(item['unit'])})</option>"
        for item in summary.get("measures", [])
    )
    form = (
        f"<details class='fold'><summary>Set a goal</summary><form method='post' action='{GOAL_ADD}'><label>Measure <select name='metric'>{options}</select></label> "
        "<label>Compare <select name='kind'><option value='latest'>The latest reading</option><option value='daily'>Each day's total</option></select></label> "
        "<label>Direction <select name='direction'><option value='at_least'>At least</option><option value='at_most'>At most</option></select></label> "
        "<label>Target <input name='target' required inputmode='decimal' maxlength='20'></label> <button type='submit'>Save goal</button></form></details>"
        if options
        else "<p>Add a reading (for example weight, steps or protein) to set a goal for it.</p>"
    )
    return f"{head}{notice}{rows or '<p>No goals yet.</p>'}{form}<p class='note'>The targets are your own. Atlas gives no advice on what they should be.</p></section>"


def health_page(
    summary: dict[str, Any] | None,
    *,
    medications: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
    writable: bool = False,
    asked: str = "",
    history: str = "",
    goals: str = "",
) -> bytes:
    if summary is None:
        body = NOT_CONNECTED
    else:
        state = _STATES.get(summary.get("state", ""), "Unknown")
        granted = summary.get("state") in {"ready", "empty"}  # a denied or unknown state shows no owner medication, receipt or form data
        parts = [f"<p class='status'>{_text(state)}. Readings: {_text(summary.get('reading_count', 0))}. Figures are computed by code on this computer.</p>"]
        if granted and receipt is not None:
            parts.append(_receipt(receipt))
        parts.append(goals if granted else "")
        # UC-018: the chosen measure's own readings replace the first-and-latest cards when the Core gave them
        parts.append(history + _figures(summary["measures"]) if granted and history else _measures(summary.get("measures", [])))
        if granted:
            if medications is not None:
                parts.append(_medications(medications, writable))
            parts.append(_forms() if writable else _NOT_WRITABLE)
            if writable:
                picker = stored_picker("health", _stored_choices(summary, medications))
                parts.append(f"<details class='fold'><summary>Ask about health records</summary>{ask_form('health')}{picker}</details>")
        body = asked + "".join(parts)
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Health</title><style>" + _CSS + _HEALTH_CSS + _HISTORY_CSS + "</style></head>"
        f"<body>{open_shell('health')}<div class='health'><h1>Health</h1><p class='pill-row'><a href='/week'>Meals and activity</a></p>{body}</div>{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def health_summary(fetch: Fetch | None) -> dict[str, Any] | None:
    """Ask the Core for the owner's health summary; None when there is no connection or the Core refuses."""
    if fetch is None:
        return None
    reply = fetch("/v1/health/summary")
    if not isinstance(reply, dict) or "measures" not in reply:
        return None
    return reply
