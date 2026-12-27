"""UC-021: persistent owner project and career tracking over existing signed records and Action Gateway.
Connected work remains an explicitly requested read-only snapshot, never combined with local record IDs.
No application is submitted and no provider is fetched by opening the local board.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from html import escape
from typing import Any
from urllib.parse import quote, urlsplit

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS

from atlas_core.work_projects import local_dependency_states

ROUTE = "/projects"
CREATE, EDIT = ROUTE + "/create", ROUTE + "/edit"
POSTS = frozenset({CREATE, EDIT})
RECORDS = "/v1/records/projects"
WORK_API = "/v1/work/projects"
ACTIONS = frozenset({"projects.create", "projects.edit"})
KEY = re.compile(r"project-[0-9a-f]{24}")
NONCE = re.compile(r"[0-9a-f]{24}")
RECORD_ID = re.compile(r"[A-Za-z0-9._-]{1,120}")
CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,8}):[0-9a-f]{20}")
VERSION = re.compile(r"[1-9][0-9]{0,8}")
RECEIPT = re.compile(r"[0-9a-f]{16}")
MAX_FORM = 24 * 1024
MAX_PAGES = 8
MAX_CARDS = 50
VIEWS = {"local": "My projects", "career": "Career", "work": "Connected work"}
STAGES = {"saved": "Saved", "applied": "Applied", "interview": "Interview", "offer": "Offer", "closed": "Closed"}
LOCAL_GROUPS = {"open": "Open", "waiting": "Waiting", "resolved": "Resolved", "unknown": "Unconfirmed"}
WORK_GROUPS = {"planned": "Planned", "active": "Active", "blocked": "Blocked", "done": "Done"}
DEPENDENCIES = {
    "none": "No dependency recorded",
    "reported_done": "Dependencies reported done",
    "pending": "Waiting on unfinished work",
    "not_reported": "Dependency not included or status unknown",
    "conflict": "Not ready: dependency conflict",
}
FIELDS = {"due_on": 10, "blocked_by": 120, "deliverable": 500, "blocker": 500, "decision": 1800, "reference": 500}
REFUSALS = {
    "conflict": "Nothing changed. This record was edited since you opened it.",
    "dependency_cycle": "Nothing changed. That dependency would form a cycle.",
    "dependency_open": "Nothing changed. Finish the recorded dependencies first.",
    "dependency_missing": "Nothing changed. A dependency is no longer available.",
    "not_found": "Nothing changed. The record is no longer available.",
    "invalid": "Nothing changed. Check the fields.",
    "bad_date": "Nothing changed. Check the date.",
}
PAGE_CSS = """
.prj-chips{display:flex;gap:8px;flex-wrap:wrap;margin:15px 0}.prj-chips a{display:inline-flex;padding:7px 12px;min-height:40px;border-radius:999px;border:1px solid var(--line);font-size:.92rem;color:var(--ink);background:var(--surface)}
.prj-chips a[aria-current=page]{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.prj-summary{display:flex;flex-wrap:wrap;gap:9px 20px;margin:12px 0;padding:12px 14px;background:var(--surface-2);border-radius:var(--radius-s);font-size:.93rem}
.prj-board{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:13px;margin:15px 0}
.prj-column{min-width:0;align-self:start}.prj-column>h2{font-size:1.04rem;margin:10px 0}.prj-card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:15px;margin-bottom:12px;overflow-wrap:anywhere}
.prj-card h3{margin:4px 0;line-height:1.35}.prj-card dl{margin:10px 0}.prj-card dt{color:var(--muted);font-size:.8rem;margin-top:8px}.prj-card dd{margin:0;white-space:pre-wrap}
.prj-meta{color:var(--muted);font-size:.82rem}.prj-warn{color:var(--warn);font-weight:650}.prj-form{display:grid;gap:9px;min-width:0}.prj-form label{display:grid;gap:3px;min-width:0}.prj-form input,.prj-form select,.prj-form textarea{min-width:0;max-width:100%;width:100%}.prj-form textarea{min-height:65px}.prj-form button{justify-self:start}
.prj-card details>summary,.prj-add>summary{cursor:pointer;font-weight:650}
"""


@dataclass(frozen=True)
class Snapshot:
    """A snapshot of project rows with the total count and whether every row was read."""

    rows: list[dict[str, Any]]
    total: int
    complete: bool


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _view(value: object) -> str:
    return value if isinstance(value, str) and value in VIEWS else "local"


def _append_page(reply: object, records: list[dict[str, Any]], total: int | None, seen: set[str]) -> tuple[int, str | None]:
    if not isinstance(reply, dict):
        raise ValueError("unavailable")
    rows, count, cursor = reply.get("records"), reply.get("total"), reply.get("next_cursor")
    if not isinstance(rows, list) or type(count) is not int or count < 0 or reply.get("offset") != len(records) or (total is not None and count != total):
        raise ValueError("page")
    if any(
        not isinstance(row, dict) or not isinstance(row.get("fields"), dict) or not isinstance(row.get("id"), str) or not RECORD_ID.fullmatch(row["id"])
        for row in rows
    ):
        raise ValueError("row")
    ids = {row["id"] for row in rows}
    if ids & seen or len(ids) != len(rows):
        raise ValueError("duplicate")
    records.extend(rows)
    seen.update(ids)
    if cursor is None and len(records) != count:
        raise ValueError("incomplete")
    if cursor is not None and (not isinstance(cursor, str) or not CURSOR.fullmatch(cursor) or len(records) >= count or not rows):
        raise ValueError("cursor")
    return count, cursor


def local_records(link: Any) -> Snapshot | None:
    """A refused later page discards the snapshot instead of mixing revisions."""
    if link is None:
        return None
    rows: list[dict[str, Any]] = []
    cursor, total = "", None
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        reply = link.fetch(RECORDS + ("?cursor=" + cursor if cursor else ""))
        try:
            total, cursor = _append_page(reply, rows, total, seen)
        except ValueError:
            return None
        if cursor is None:
            return Snapshot(rows, total, True)
    return Snapshot(rows, total, False) if total is not None else None


def _career(row: dict[str, Any]) -> bool:
    return bool(row["fields"].get("application_stage") or row["fields"].get("employer"))


def _group(row: dict[str, Any], dependency: str, view: str) -> str:
    fields = row["fields"]
    if view == "career":
        return fields.get("application_stage") if fields.get("application_stage") in STAGES else "unknown"
    if fields.get("status") == "resolved":
        return "resolved"
    if fields.get("status") != "open":
        return "unknown"
    return "waiting" if fields.get("blocker") or dependency not in {"none", "reported_done"} else "open"


def _date(value: object) -> date | None:
    try:
        result = date.fromisoformat(value)
        return result if result.isoformat() == value else None
    except (ValueError, TypeError):
        return None


def _due(value: object, today: date, done: bool) -> str:
    if not (day := _date(value)):
        return "Date not recorded" if not value else "Date not confirmed"
    delta = (day - today).days
    state = "" if done else " · Today" if delta == 0 else f" · {-delta} days overdue" if delta < 0 else f" · in {delta} days"
    return f"<time datetime='{day}'>{day}</time>{_e(state)}"


def _reference(value: str) -> str:
    if not value:
        return "No source recorded"
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme == "https" and bool(parsed.hostname) and parsed.netloc.lower() == parsed.hostname and bool(parsed.path) and not parsed.query
    except ValueError:
        valid = False
    source = f" · <a href='{_e(value)}' target='_blank' rel='noopener noreferrer'>Open recorded source</a>" if valid else ""
    return f"{_e(value)}{source} <small>(recorded by you; not checked here)</small>"


def _tabs(view: str) -> str:
    chips = []
    for key, label in VIEWS.items():
        current = " aria-current='page'" if key == view else ""
        chips.append(f"<a href='{ROUTE}?view={key}'{current}>{_e(label)}</a>")
    return "<nav class='prj-chips' aria-label='Project views'>" + "".join(chips) + "</nav>"


def _options(choices: Mapping[str, str], selected: object = None) -> str:
    return "".join(f"<option value='{_e(key)}'{' selected' if key == selected else ''}>{_e(label)}</option>" for key, label in choices.items())


def _box(name: str, label: str, value: object = "", *, limit: int = 200, required: bool = False) -> str:
    return f"<label>{_e(label)} <input name='{name}' maxlength='{limit}' value='{_e(value)}'{' required' if required else ''}></label>"


def _textarea(name: str, label: str, value: object = "") -> str:
    return f"<label>{_e(label)} <textarea name='{name}' maxlength='{FIELDS[name]}'>{_e(value)}</textarea></label>"


def _dependencies(rows: list[dict[str, Any]]) -> str:
    return "<datalist id='project-deps'>" + "".join(f"<option value='{_e(r['id'])}'>{_e(r.get('title', r['id']))}</option>" for r in rows) + "</datalist>"


def _edit_fields(row: dict[str, Any] | None, view: str, submitted: Mapping[str, str] | None = None) -> str:
    fields = row["fields"] if row is not None else {}
    if submitted is not None:
        fields = {name: submitted.get(name, "") for name in FIELDS}
        fields |= {"status": submitted.get("status", ""), "employer": submitted.get("employer", ""), "application_stage": submitted.get("stage", "")}
    title = _box(
        "title",
        "Rename (leave blank to keep title)" if row else ("Role or opportunity" if view == "career" else "Project name"),
        (submitted or {}).get("title", ""),
        required=row is None,
    )
    if view == "career":
        extra = _box("employer", "Employer", fields.get("employer", ""), limit=120, required=True)
        extra += f"<label>Recorded application stage <select name='stage' required>{_options({'': 'Choose stage'} | STAGES, fields.get('application_stage', 'saved'))}</select></label>"
    else:
        extra = f"<label>Status <select name='status' required>{_options({'': 'Choose status', 'open': 'Open', 'resolved': 'Resolved'}, fields.get('status', 'open'))}</select></label>"
    due = fields.get("due_on", "")
    kind = "text" if due and not _date(due) else "date"
    return (
        title
        + extra
        + (
            f"<label>{'Follow-up date' if view == 'career' else 'Deadline'} <input name='due_on' type='{kind}' maxlength='10' value='{_e(due)}'></label>"
            + _textarea("deliverable", "Next action / deliverable", fields.get("deliverable", ""))
            + _textarea("blocker", "Blocker", fields.get("blocker", ""))
            + f"<label>Blocked by local project (record ID, leave blank for none) <input name='blocked_by' list='project-deps' maxlength='120' value='{_e(fields.get('blocked_by', ''))}'></label>"
            + _textarea("decision", "Your suitability / decision notes or draft" if view == "career" else "Decision / notes", fields.get("decision", ""))
            + _box("reference", "Source or reference", fields.get("reference", ""), limit=FIELDS["reference"])
        )
    )


def _form(row: dict[str, Any] | None, view: str) -> str:
    action = EDIT if row is not None else CREATE
    state = {"view": view, "nonce": secrets.token_hex(12)} | ({"id": row["id"], "version": row["version"]} if row is not None else {})
    hidden = "".join(f"<input type='hidden' name='{key}' value='{_e(value)}'>" for key, value in state.items())
    words = "Save changes" if row else "Save opportunity" if view == "career" else "Add project"
    return f"<form method='post' action='{action}' class='prj-form'>{hidden}{_edit_fields(row, view)}<button type='submit'>{words}</button></form>"


def _dependency_link(identity: str, visible: dict[str, dict[str, Any]]) -> str:
    row = visible.get(identity)
    if row is None:
        return f"{_e(identity)} (not included)"
    view = "career" if _career(row) else "local"
    return f"<a href='{ROUTE}?view={view}&amp;focus={quote(identity)}#prj-{quote(identity)}'>{_e(row.get('title', identity))}</a>"


def _detail_list(lines: list[tuple[str, str]]) -> str:
    return "<dl>" + "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in lines) + "</dl>"


def _local_card(row: dict[str, Any], visible: dict[str, dict[str, Any]], state: str, view: str, today: date) -> str:
    fields, ident = row["fields"], row["id"]
    done = fields.get("status") == "resolved"
    issue = state not in {"none", "reported_done"}
    status = DEPENDENCIES.get(state, "Dependency status unknown")
    if done and issue:
        status = "Recorded resolved, but " + status.lower()
    employer = f"<p class='prj-meta'>{_e(fields['employer'])}</p>" if view == "career" and fields.get("employer") else ""
    lines = [
        ("Next action / deliverable", _e(fields.get("deliverable") or "Not recorded")),
        ("Blocker", _e(fields.get("blocker") or "None recorded")),
        ("Depends on", _dependency_link(fields["blocked_by"], visible) if fields.get("blocked_by") else "None recorded"),
        ("Decision / notes", _e(fields.get("decision") or "Not recorded")),
        ("Source or reference", _reference(str(fields.get("reference") or ""))),
    ]
    return (
        f"<article id='prj-{_e(ident)}' class='prj-card'><h3>{_e(row.get('title', 'Untitled'))}</h3>{employer}<p>{_due(fields.get('due_on'), today, done)}</p>"
        f"<p class='{'prj-warn' if issue else 'prj-meta'}'>{_e(status)}</p>{_detail_list(lines)}"
        f"<p class='prj-meta'>Your local record · {_e(ident)} · version {_e(row.get('version', '?'))}</p>"
        f"<details><summary>Edit recorded details</summary>{_form(row, view)}</details></article>"
    )


def _columns(groups: Mapping[str, str], cards: dict[str, list[str]]) -> str:
    return (
        "<div class='prj-board'>"
        + "".join(
            f"<section class='prj-column'><h2>{_e(label)} · {len(cards.get(key, []))}</h2>{''.join(cards.get(key, [])) or '<p>No recorded items in this column.</p>'}</section>"
            for key, label in groups.items()
        )
        + "</div>"
    )


def _display_page(rows: list[dict[str, Any]], offset: str, focus: str) -> tuple[list[dict[str, Any]], int]:
    index = next((i for i, row in enumerate(rows) if row["id"] == focus), None)
    start = index if index is not None else int(offset) if re.fullmatch(r"[0-9]{1,6}", offset) else 0
    start = min(start // MAX_CARDS * MAX_CARDS, max(0, (len(rows) - 1) // MAX_CARDS * MAX_CARDS))
    return rows[start : start + MAX_CARDS], start


def _navigation(view: str, start: int, total: int, count: int) -> str:
    if total <= MAX_CARDS:
        return ""
    previous = f"<a href='{ROUTE}?view={view}&amp;offset={start - MAX_CARDS}'>Previous</a>" if start else ""
    following = f"<a href='{ROUTE}?view={view}&amp;offset={start + MAX_CARDS}'>Next</a>" if start + count < total else ""
    return f"<nav class='prj-chips' aria-label='Project listing pages'>{previous}<span>Items {start + 1}–{start + count} of {total}</span>{following}</nav>"


def _local_body(snapshot: Snapshot | None, view: str, today: date, offset: str, focus: str) -> str:
    if snapshot is None:
        return empty_state(
            "Local records unavailable", "The Core did not return a consistent snapshot. Nothing is shown or changed.", ROUTE + "?view=" + view, "Try again"
        )
    rows = sorted(snapshot.rows, key=lambda row: (_date(row["fields"].get("due_on")) or date.max, str(row.get("title", "")).casefold(), row["id"]))
    visible = [row for row in rows if _career(row) == (view == "career")]
    displayed, start = _display_page(visible, offset, focus)
    by_id, states = {row["id"]: row for row in rows}, local_dependency_states(rows)
    cards: dict[str, list[str]] = {}
    for row in displayed:
        state = states[row["id"]]
        cards.setdefault(_group(row, state, view), []).append(_local_card(row, by_id, state, view, today))
    completeness = "Complete local snapshot." if snapshot.complete else "Partial snapshot; older records and their dependencies are not all shown."
    summary = f"<p class='prj-summary' role='status'>{len(displayed)} of {len(visible)} in this view · {len(rows)} of {snapshot.total} local project records read. {_e(completeness)}</p>"
    explain = (
        "<p>Your own application stages and suitability notes. Saving a stage does not contact an employer or submit an application.</p>"
        if view == "career"
        else "<p>Your saved deliverables, decisions and deadlines.</p>"
    )
    if focus and not any(row["id"] == focus for row in visible):
        explain += "<p role='alert'>That project is not in this returned view.</p>"
    title = "Save an opportunity" if view == "career" else "New project"
    groups = STAGES | {"unknown": "Stage not recorded"} if view == "career" else LOCAL_GROUPS
    return (
        explain
        + summary
        + _dependencies(rows)
        + f"<details class='card prj-add'><summary>{title}</summary>{_form(None, view)}</details>"
        + _navigation(view, start, len(visible), len(displayed))
        + _columns(groups, cards)
    )


def _work_card(row: dict[str, Any], reported: dict[str, dict[str, Any]], today: date) -> str:
    dependencies = ", ".join(
        f"{reported[dep].get('title', dep)} ({reported[dep].get('stage', 'unknown')})" if dep in reported else f"{dep} (not reported)"
        for dep in row.get("depends_on", [])
    )
    lines = [
        ("Deliverable", _e(row.get("deliverable") or "Not reported")),
        ("Blocker", _e(row.get("blocker") or "None reported")),
        ("Depends on", _e(dependencies or "None reported")),
    ]
    return f"<article class='prj-card'><h3>{_e(row.get('title', 'Untitled'))}</h3><p>{_due(row.get('due'), today, row.get('stage') == 'done')}</p><p class='prj-meta'>{_e(DEPENDENCIES.get(row.get('dependency_state'), 'Dependency state unavailable'))}</p>{_detail_list(lines)}<p class='prj-meta'>Connected work service · item {_e(row.get('id', '?'))}</p></article>"


def _work_body(link: Any, today: date) -> str:
    report = link.fetch(WORK_API) if link is not None else None
    if not isinstance(report, dict) or report.get("state") != "available":
        return empty_state(
            "Connected work unavailable",
            "No live project status is shown. Connect the authorised service in Settings if you want to use it.",
            "/connections",
            "Connections",
        )
    rows = report.get("projects") or []
    by_id = {row["id"]: row for row in rows}
    cards: dict[str, list[str]] = {}
    for row in rows:
        stage = row.get("stage")
        if stage in WORK_GROUPS:
            cards.setdefault(stage, []).append(_work_card(row, by_id, today))
    coverage = "More items exist at this service; this list is partial." if report.get("more") else "Complete reported list for this service only."
    return (
        "<p>Explicit read from the one currently connected work service. These are provider-reported statuses, not your personal records. No write, external message or second provider is requested here.</p>"
        + f"<p class='prj-summary' role='status'>{len(rows)} reported items. {_e(coverage)}</p>{_columns(WORK_GROUPS, cards)}"
    )


def page(link: Any, today: date, view: str = "local", *, notice: str = "", receipt: str = "", offset: str = "", focus: str = "", draft_html: str = "") -> bytes:  # noqa: PLR0913 - one view and its optional owner draft
    """Render the projects page for the local or career view."""
    view = _view(view)
    status = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    if RECEIPT.fullmatch(receipt):
        status += f"<p class='prj-meta'>Receipt {_e(receipt)} · <a href='/actions?receipt={_e(receipt)}'>View activity or undo</a></p>"
    body = _work_body(link, today) if view == "work" else _local_body(local_records(link), view, today, offset, focus)
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Atlas Projects</title><style>{CSS}{PAGE_CSS}</style></head><body>{open_shell('projects')}<h1>Projects and career</h1>{_tabs(view)}{status}{draft_html}{body}{close_shell()}</body></html>"
    ).encode()


def _clean(form: Mapping[str, str], name: str, limit: int) -> str:
    value = form.get(name, "").strip()
    if len(value) > limit or "\x00" in value:
        raise ValueError(name)
    return value


def _fields(form: Mapping[str, str], view: str) -> dict[str, str]:
    fields = {name: _clean(form, name, limit) for name, limit in FIELDS.items()}
    if fields["due_on"] and not _date(fields["due_on"]):
        raise ValueError("date")
    if fields["blocked_by"] and not RECORD_ID.fullmatch(fields["blocked_by"]):
        raise ValueError("dependency")
    if view == "career":
        employer, stage = _clean(form, "employer", 120), form.get("stage", "")
        if not employer or stage not in STAGES:
            raise ValueError("stage")
        fields |= {"employer": employer, "application_stage": stage, "status": "resolved" if stage == "closed" else "open"}
    else:
        status = form.get("status")
        if status not in {"open", "resolved"}:
            raise ValueError("status")
        fields["status"] = status
    return fields


def change(path: str, form: Mapping[str, str], today: date) -> tuple[str, dict[str, Any], str]:
    """Check a projects form change and return its name, payload and key; raise on bad input."""
    nonce, view = form.get("nonce", ""), form.get("view")
    if path not in POSTS or not NONCE.fullmatch(nonce) or view not in {"local", "career"}:
        raise ValueError("form")
    fields, title = _fields(form, view), _clean(form, "title", 200)
    if path == CREATE:
        if not title:
            raise ValueError("title")
        recorded = form.get("recorded_on") or today.isoformat()
        recorded_day = _date(recorded)
        if recorded_day is None or recorded_day > today:
            raise ValueError("recorded_date")
        return "projects.create", {"id": "project-" + nonce, "title": title, "date": recorded, "fields": fields}, "project-" + nonce
    ident, version = form.get("id", ""), form.get("version", "")
    if not RECORD_ID.fullmatch(ident) or not VERSION.fullmatch(version):
        raise ValueError("record")
    payload: dict[str, Any] = {"id": ident, "expected_version": int(version), "fields": fields}
    if title:
        payload["title"] = title
    return "projects.edit", payload, "project-" + nonce


def _draft_review(path: str, form: Mapping[str, str], view: str, today: date, *, retry: bool = False, new_nonce: bool = False, stale: bool = False) -> str:
    """Keep the owner's submitted fields local to this response; an uncertain save can only retry its same payload/key."""
    if path not in POSTS or form.get("view") not in {"local", "career"}:
        return ""
    row = None
    if path == EDIT:
        ident, version = form.get("id", ""), form.get("version", "")
        if not RECORD_ID.fullmatch(ident) or not VERSION.fullmatch(version):
            return ""
        row = {"id": ident, "version": version, "fields": {}}
    nonce = form.get("nonce", "")
    state = {"view": view, "nonce": secrets.token_hex(12) if new_nonce or not NONCE.fullmatch(nonce) else nonce}
    if row:
        state |= {"id": str(row["id"]), "version": str(row["version"])}
    else:
        recorded = _date(form.get("recorded_on"))
        state["recorded_on"] = recorded.isoformat() if recorded and recorded <= today else today.isoformat()
    title = "Review the same unconfirmed save" if retry else "Your unsaved draft"
    if retry or stale:
        fields = {name: form.get(name, "") for name in ("title", *FIELDS, *(("employer", "stage") if view == "career" else ("status",)))}
        state |= fields
        controls = _detail_list([(name.replace("_", " ").capitalize(), _e(value)) for name, value in fields.items() if value])
        explanation = "The original save may have succeeded. Review the current record below. Retrying here uses the exact same request and cannot create a fresh duplicate."
        button = "Retry same save"
        if stale:
            return f"<section class='card prj-draft'><h2>Your unsaved draft</h2><p>The record changed. Copy any intended changes into the latest record below rather than retrying an outdated version.</p>{controls}</section>"
    else:
        controls = _edit_fields(row, view, form)
        explanation = "Nothing was confirmed saved. Your entered details are retained here so you can correct them."
        button = "Correct and save"
    hidden = "".join(f"<input type='hidden' name='{key}' value='{_e(value)}'>" for key, value in state.items())
    return f"<section class='card prj-draft'><h2>{title}</h2><p>{explanation}</p><form method='post' action='{path}' class='prj-form'>{hidden}{controls}<button type='submit'>{button}</button></form></section>"


def handle(path: str, form: Mapping[str, str], link: Any, today: date) -> bytes:
    """Handle a projects form post and return the rendered page."""
    view = "career" if form.get("view") == "career" else "local"
    try:
        name, payload, key = change(path, form, today)
    except ValueError:
        return page(link, today, view, notice="Nothing changed. Check the required fields, date and source.", draft_html=_draft_review(path, form, view, today))
    reply = link.project_act(name, payload, key) if link is not None else None
    if not isinstance(reply, dict):
        reviewed = dict(form)
        if path == CREATE:
            reviewed["recorded_on"] = payload["date"]
        return page(
            link,
            today,
            view,
            notice="The Core did not confirm the change. Review the current record before trying again.",
            focus=str(payload["id"]),
            draft_html=_draft_review(path, reviewed, view, today, retry=True),
        )
    if reply.get("status") != "done":
        notice = REFUSALS.get(reply.get("code"), "The Core did not confirm the change. Review the current record before trying again.")
        # An unknown response is not a confirmed refusal: retain the exact approved request.
        if reply.get("code") not in REFUSALS:
            reviewed = dict(form)
            if path == CREATE:
                reviewed["recorded_on"] = payload["date"]
            draft = _draft_review(path, reviewed, view, today, retry=True)
        else:
            draft = _draft_review(path, form, view, today, new_nonce=True, stale=reply.get("code") == "conflict")
        return page(link, today, view, notice=notice, focus=str(payload["id"]), draft_html=draft)
    receipt = reply.get("action_id")
    return page(
        link,
        today,
        view,
        notice="Saved to your local records. No external action was taken.",
        receipt=receipt if isinstance(receipt, str) else "",
        focus=str(payload["id"]),
    )
