"""The home page of the local website: the chat only. The question box, the answer above it, and the Internet and Index buttons
(the Internet one only when the Core is connected). Everything shown is escaped.
"""

from __future__ import annotations

import os
import re
from html import escape
from pathlib import Path
from typing import Any

from atlas_chat_web import compare_controls, filter_controls
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core.documents import source_id_for


def _e(value: object) -> str:
    return escape(str(value), quote=True)


HOME_CSS = """
.content:has(.home){background:#0d0e12}
.home{background:transparent;color:#eceef4;min-height:100dvh}
.home h1,.home h2,.home strong,.home b{color:#f6f7fb}
.home p,.home small,.home span.muted{color:#aab0bf}
.home .hero{position:relative;padding:clamp(1.4rem,3.5vw,2.6rem) 0 1.2rem;overflow:hidden}
.home .hero>*:not(.hero-art){position:relative;z-index:1}
.home .hero::before{content:"";position:absolute;inset:-30% -10% auto 30%;height:620px;background:radial-gradient(closest-side,#4f5fe866,transparent 70%),radial-gradient(closest-side at 70% 60%,#2dd4bf33,transparent 70%);pointer-events:none;animation:drift 14s ease-in-out infinite alternate}
@keyframes drift{from{transform:translate3d(0,0,0) scale(1)}to{transform:translate3d(-4%,3%,0) scale(1.08)}}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
.home .rise{animation:rise .7s cubic-bezier(.2,.8,.2,1) both}
.home .rise.d2{animation-delay:.12s}.home .rise.d3{animation-delay:.24s}.home .rise.d4{animation-delay:.36s}

.home .eyebrow{display:inline-flex;align-items:center;gap:.5rem;font:600 .78rem/1 var(--sans);letter-spacing:.14em;text-transform:uppercase;color:#a9b4ff;margin:0 0 1.3rem}
.home .eyebrow i{width:.45rem;height:.45rem;border-radius:50%;background:#5eead4;box-shadow:0 0 0 4px #5eead422}
.home h1{font-family:var(--serif);font-weight:500;font-size:clamp(3rem,8.4vw,6.6rem);line-height:.96;letter-spacing:-.04em;margin:0 0 1.2rem;max-width:13ch}
.home h1 em{font-style:italic;color:#a9b4ff}
.home .lede{font-size:1.12rem;max-width:38rem;margin:0 0 2rem}
.home .bar{display:flex;align-items:center;gap:.7rem;max-width:44rem;padding:.4rem .4rem .4rem 1.2rem;border-radius:18px;background:#15171e;border:1px solid #2a2e3a;box-shadow:0 30px 60px -30px #000}
.home .bar:focus-within{border-color:#8f9bff;box-shadow:0 0 0 4px #8f9bff33}
.home .bar svg{width:22px;height:22px;stroke:#8c94a6;fill:none;stroke-width:2;flex:none}
.home .bar input{flex:1;min-width:0;border:0;background:transparent;font:1.08rem/1.4 var(--sans);color:#f6f7fb;padding:.72rem 0;outline:none}
.home .bar input::placeholder{color:#8c94a6}
.home .bar button{border:0;border-radius:12px;background:#8f9bff;color:#0d0e12;font:700 .98rem/1 var(--sans);padding:.95rem 1.35rem;cursor:pointer}
.home .bar button:hover{filter:brightness(1.08)}
@media (prefers-reduced-motion:reduce){.home *,.home *::before,.home *::after{animation:none!important;transition:none!important}.home .bento a:hover{transform:none}}
"""


PROJECTS_PATH = "/v1/work/projects"
_DEPENDENCY = {
    "none": "No dependencies.",
    "pending": "Waiting on unfinished work.",
    "reported_done": "Dependencies reported done.",
    "not_reported": "Partial: a dependency was not reported, so this is not shown as ready.",
    "conflict": "Not ready: the dependencies form a cycle.",
}


def projects_panel(report: dict[str, Any] | None) -> str:
    """WRK-01: the Core's project snapshot as sentences: stage, date, blocker and dependencies, with anything partial said so.
    Empty when no work service is connected or the Core did not answer."""
    state = report.get("state") if isinstance(report, dict) else None
    if state == "unavailable":
        return "<h2>Work projects</h2><p role='status'>The connected work service could not be read, so no project status is shown.</p>"
    if report is None or state != "available":
        return ""
    rows = [row for row in report.get("projects") or [] if isinstance(row, dict)]
    seen = {str(row.get("id")): row for row in rows}

    def depends(identity: str) -> str:
        other = seen.get(identity)
        return f"{other.get('title')} ({other.get('stage')})" if other else f"{identity} (not reported)"

    items = []
    for row in rows:
        blocker = str(row.get("blocker") or "") or ("not reported" if row.get("stage") == "blocked" else "none reported")
        links = ", ".join(depends(str(d)) for d in row.get("depends_on") or [])
        items.append(
            f"<li><strong>{_e(row.get('title'))}</strong><br>Stage: {_e(row.get('stage'))}. Date: {_e(row.get('due') or 'not reported')}. "
            f"Blocker: {_e(blocker)}.<br>Depends on: {_e(links or 'nothing')}. {_e(_DEPENDENCY.get(str(row.get('dependency_state')), 'Not reported.'))}"
            + (f"<br>Deliverable: {_e(row['deliverable'])}" if row.get("deliverable") else "")
            + "</li>"
        )
    partial = "<p role='status'><strong>Partial list:</strong> the work service has more projects than are shown here.</p>" if report.get("more") else ""
    listed = f"<ul>{''.join(items)}</ul>" if items else "<p>No project was reported.</p>"
    return f"<h2>Work projects</h2><p><small>Read just now from your connected work service; nothing is changed there.</small></p>{partial}{listed}"


def home_page(
    site: Any,
    notice: str = "",
    core_html: str | None = None,
    internet: bool | None = None,
    panel: str = "",
    draft: str = "",
    filters: dict[str, str] | None = None,
) -> bytes:
    """The home page is the chat: the conversation above, the question box at the bottom, and the Internet switch. `internet` is the
    public-research state from the Core (None when the Core is not connected). `draft` is accepted speech (UC-013), put in the editable question box."""
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    index_button = (
        "<form method='post' action='/index/run'><button type='submit'>Index now</button></form>" if getattr(site, "core_link", None) is not None else ""
    )  # one indexing action for the whole app: only when the Core is connected
    if internet is None:
        switch = "<p class='lede'>Internet: the Core is not connected.</p>"
    elif internet:
        switch = "<form method='post' action='/internet/disconnect'><button type='submit'>Internet: on (disconnect)</button></form>"
    else:
        switch = "<form method='post' action='/internet/connect'><button type='submit'>Internet: off (connect)</button></form>"
    answer = f"<div class='chat-log'>{core_html}</div>" if core_html else ""
    tools = ""  # SRC-07 / SRC-08: the filters and the document comparison, only when the Core is connected
    if getattr(site, "core_link", None) is not None:
        files = getattr(site, "files", None)
        tools = filter_controls(filters or {}) + compare_controls(files() if files is not None and site.docs is not None else [])
    elif getattr(site, "docs", None) is not None:  # SRC-02 / DOC-03: the direct search of the folder needs no Core
        tools = "<p><button type='submit' form='home-ask' name='search_only' value='1'>Search only (no answer)</button></p>"
    page = (
        "<div class='home'><section class='hero'>"
        "<p class='eyebrow rise'><i></i>On this computer</p>"
        "<h1 class='rise d2'>Ask about <em>your files.</em></h1>"
        f"{alert}{answer}{panel}"
        "<form id='home-ask' class='bar rise d4' method='post' action='/chat' role='form' aria-label='Chat'>"
        f"<input type='text' name='q' value='{_e(draft[:2000])}' aria-label='Ask a question' placeholder='Ask a question, for example: what did the boiler repair cost?'>"
        "<button type='submit'>Ask</button></form>"
        f"{tools}"
        f"<div class='controls'>{switch}{index_button}<a class='btn' href='/goal'>Plan a goal</a><a class='btn' href='/calendar'>Calendar</a><a class='btn' href='/letters'>Read a letter</a>"
        "<a class='btn' href='/changes'>What changed?</a><a class='btn' href='/history'>Past questions</a>"
        "<a class='btn' href='/capabilities'>Help: what can Atlas do?</a></div>"
        "</section></div>"
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + HOME_CSS + "</style></head>"
        "<body>" + open_shell("home") + page + close_shell() + "</body></html>"
    )
    return html.encode()


BULK_DOMAINS = ("calendar", "contacts", "notes", "travel", "inventory", "admin", "projects", "commitments")
BULK_KINDS = ("archive", "rename", "set_field")
BULK_OPS = {"preview": "/v1/actions/bulk/preview", "execute": "/v1/actions/bulk/execute", "status": "/v1/actions/bulk/status", "undo": "/v1/actions/bulk/undo"}
_RECEIPT_STATUS = {"done": "Done", "outcome_unknown": "Outcome unknown"}
_UNDO_STATUS = {
    "available": "Can be undone",
    "undone": "Undone",
    "undo_outcome_unknown": "Undo outcome unknown",
    "not_reversible": "Cannot be undone",
    "unavailable": "Cannot be undone now",
}


def bulk_body(op: str, form: dict[str, str]) -> dict[str, Any] | None:
    """UC-035: the Core's request body for one bulk call, built from the form. None when the form cannot make one (the Core checks the rest)."""
    if op == "preview":
        return _bulk_preview_body(form)
    if op == "execute":
        count = form.get("count", "")
        return {"preview_id": form.get("preview_id", ""), "set_digest": form.get("set_digest", ""), "count": int(count)} if count.isdigit() else None
    return {"bulk_id": form.get("bulk_id", "")} if op in ("status", "undo") else None


def _bulk_preview_body(form: dict[str, str]) -> dict[str, Any] | None:
    kind, domain = form.get("kind", ""), form.get("domain", "")
    ids = [item.strip() for item in form.get("ids", "").split(",") if item.strip()]
    if kind not in BULK_KINDS or domain not in BULK_DOMAINS or not ids:
        return None
    body: dict[str, Any] = {"kind": kind, "domain": domain, "ids": ids}
    if kind == "rename":
        body.update(find=form.get("find", ""), replace=form.get("replace", ""))
    elif kind == "set_field":
        body.update(field=form.get("field", ""), value=form.get("value", ""))
    return body


def _receipt_rows(page: dict[str, Any]) -> str:
    rows = []
    for item in page.get("receipts", []):
        action_id = str(item.get("action_id") or "")
        undo_state = str(item.get("undo", ""))
        undo = ""
        if undo_state == "available" and re.fullmatch(r"[0-9a-f]{16}", action_id):
            undo = f"<form method='post' action='/actions/undo'><input type='hidden' name='action_id' value='{_e(action_id)}'><button type='submit'>Undo</button></form>"
        rows.append(
            f"<tr><td>{_e(item.get('action', ''))}</td><td>{_e(_RECEIPT_STATUS.get(str(item.get('status', '')), 'Unknown'))}</td>"
            f"<td>{_e(_UNDO_STATUS.get(undo_state, 'Unknown'))}</td><td>{undo}</td></tr>"
        )
    table = (
        f"<table><thead><tr><th>Action</th><th>Status</th><th>Undo</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        if rows
        else "<p>No actions yet.</p>"
    )
    links = []
    if page.get("previous"):
        links.append(f"<a href='/actions?cursor={_e(page['previous'])}'>Newer</a>")
    if page.get("next"):
        links.append(f"<a href='/actions?cursor={_e(page['next'])}'>Older</a>")
    return table + (f"<p>{' · '.join(links)}</p>" if links else "")


def _bulk_forms(reply: dict[str, Any] | None) -> str:
    options = "".join(f"<option>{d}</option>" for d in BULK_DOMAINS)
    kinds = "".join(f"<option>{k}</option>" for k in BULK_KINDS)
    preview = (
        "<form method='post' action='/actions/bulk/preview'><h3>Preview a bulk change</h3>"
        f"<label>Area <select name='domain'>{options}</select></label> <label>Change <select name='kind'>{kinds}</select></label><br>"
        "<label>Record ids (comma separated) <input name='ids' required></label><br>"
        "<label>Find <input name='find'></label> <label>Replace with <input name='replace'></label><br>"
        "<label>Field <input name='field'></label> <label>Value <input name='value'></label><br>"
        "<button type='submit'>Preview</button></form>"
    )
    return preview + _bulk_reply(reply)


PREVIEW_SAMPLE = 20  # UC-035: the first records shown before the change runs; the rest are said, never silently cut


def _preview_items(reply: dict[str, Any]) -> str:
    """UC-035: each affected record with its exact value before and after the change, shown before anything runs."""
    items = [item for item in reply.get("items") or [] if isinstance(item, dict)]
    rows = "".join(
        f"<li>{_e(item.get('title', ''))}: <span>{_e(item.get('before', ''))}</span> → <strong>{_e(item.get('after', ''))}</strong></li>"
        for item in items[:PREVIEW_SAMPLE]
    )
    more = f"<p>{len(items) - PREVIEW_SAMPLE} more records are affected and will change too.</p>" if len(items) > PREVIEW_SAMPLE else ""
    skipped = len(reply.get("not_affected") or [])
    left = f"<p>{_e(skipped)} selected records are left alone.</p>" if skipped else ""
    listing = f"<ol>{rows}</ol>" if rows else "<p>No record would change.</p>"
    return f"<h4>What will change</h4>{listing}{more}{left}"


def _bulk_reply(reply: dict[str, Any] | None) -> str:
    if reply is None:
        return "<p>The Core did not run that bulk step. Nothing was changed by this step.</p>"
    summary = f"<p>Status: {_e(reply.get('status', ''))}. Code: {_e(reply.get('code', ''))}. Records: {_e(reply.get('count', 0))}.</p>"
    if "preview_id" in reply:  # a preview: the only way to run it is the execute form, with exactly this set
        return (
            summary
            + f"<p>Preview {_e(reply['preview_id'])} lists {_e(reply.get('count', 0))} records. Nothing is changed until you run it.</p>"
            + _preview_items(reply)
            + "<form method='post' action='/actions/bulk/execute'>"
            f"<input type='hidden' name='preview_id' value='{_e(reply['preview_id'])}'>"
            f"<input type='hidden' name='set_digest' value='{_e(reply.get('set_digest', ''))}'>"
            f"<input type='hidden' name='count' value='{_e(reply.get('count', 0))}'>"
            "<button type='submit'>Run this bulk change</button></form>"
        )
    bulk_id = str(reply.get("bulk_id", ""))
    if re.fullmatch(r"[0-9a-f]{16}", bulk_id):
        return summary + (
            "<form method='post' action='/actions/bulk/status'>"
            f"<input type='hidden' name='bulk_id' value='{_e(bulk_id)}'><button type='submit'>Check status</button></form>"
            "<form method='post' action='/actions/bulk/undo'>"
            f"<input type='hidden' name='bulk_id' value='{_e(bulk_id)}'><button type='submit'>Undo this bulk change</button></form>"
        )
    return summary


def actions_page(connected: bool, receipts: dict[str, Any] | None, notice: str = "", bulk: dict[str, Any] | None = None) -> bytes:
    """UC-015 and UC-035: the owner's action receipts with undo, and the bulk change steps. Everything from the Core is escaped."""
    if not connected:
        body = empty_state("Actions are not connected", "Start Atlas with the Core connection to see and undo actions.", "/home", "Back to home")
    else:
        alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
        listing = _receipt_rows(receipts) if receipts is not None else "<p>The Core did not return the action receipts.</p>"
        body = f"{alert}<section><h2>Action receipts</h2>{listing}</section><section><h2>Bulk changes</h2>{_bulk_forms(bulk)}</section>"
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Actions</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('actions')}<h1>Actions</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


# ---- UC-005, UC-031, UC-032: "what changed", past questions and "what can Atlas do?" -------------------------------------------------------
CHANGES_PAGE_PATH, SEEN_PATH = "/v1/changes/page", "/v1/changes/seen"
CONVERSATIONS_SEARCH, CONVERSATIONS_CHANGE = "/v1/conversations/search", "/v1/conversations/change"
CAPABILITIES_PATH = "/v1/capabilities"
POST_PATHS = frozenset({"/changes/seen", "/history/search", "/history/change", "/history/delete", "/history/delete/approve", "/history/delete/keep"})
REVIEW, APPROVE = "/v1/actions/pending/review", "/v1/actions/approve"  # the existing approval routes, used for a deletion only
VIEWS = ("active", "archived", "all")
MARKS = {"pin": "Pinned.", "unpin": "Unpinned.", "archive": "Archived.", "unarchive": "Restored from the archive."}
RETENTION = {"kept_until_deleted": "Past questions are kept until you delete them."}
ANSWER_WORDS = {"ready": "answer saved", "withheld": "answer withheld: a source is no longer allowed", "none": "no answer", "pending": "still running"}
_TASK = re.compile(r"[A-Za-z0-9_-]{8,64}")
_CHANGE_CURSOR = re.compile(r"[0-9]{1,10}\.[0-9a-f]{64}")


def _page(title: str, body: str) -> bytes:
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_e(title)}</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('home')}<h1>{_e(title)}</h1><p><a href='/home'>Back to home</a></p>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def _not_connected(title: str) -> bytes:
    return _page(title, empty_state("The Core is not connected", "Start Atlas with the Core connection to use this.", "/home", "Back to home"))


def _status(notice: str) -> str:
    return f"<p role='status'>{_e(notice)}</p>" if notice else ""


def _hidden(**fields: object) -> str:
    return "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())


def _file_names(folder: Path | None) -> dict[str, str]:
    """The Core's document ids for the files in the folder now, so a change can be shown by name. Names only; no file is opened."""
    names: dict[str, str] = {}
    if folder is None:
        return names
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            relative = (Path(root) / name).relative_to(folder).as_posix()
            names[source_id_for(relative)] = relative
    return names


def _change_rows(summary: dict[str, Any], folder: Path | None) -> str:
    since = summary.get("since", "")
    records = "".join(
        f"<li><strong>{_e(r.get('change'))}</strong>: {_e(r.get('title'))} <small>({_e(r.get('domain'))} record, {_e(r.get('at'))})</small></li>"
        for r in summary.get("records") or []
    )
    sources = [s for s in summary.get("sources") or [] if isinstance(s, dict)]
    names = _file_names(folder) if any(s.get("source_type") == "documents" for s in sources) else {}
    rows = []
    for item in sources:
        ident = str(item.get("source_id"))
        name = names.get(ident) if item.get("source_type") == "documents" else None
        when = f"file time {item['dated']}" if item.get("dated") else f"some time between {since} and {summary.get('as_of')}"
        rows.append(
            f"<li><strong>{_e(item.get('change'))}</strong>: {_e(name or 'item ' + ident)} "
            f"<small>(source: {_e(item.get('source_type'))}; {_e(when)})</small></li>"
        )
    listed = records + "".join(rows)
    return f"<ul>{listed}</ul>" if listed else ""


def _changes_body(link: Any, folder: Path | None, cursor: str, notice: str) -> str:
    if cursor and not _CHANGE_CURSOR.fullmatch(cursor):
        cursor = ""
    reply = link.post(CHANGES_PAGE_PATH, {"cursor": cursor or None})
    if reply is None or not isinstance(reply.get("summary"), dict):
        return _status(notice) + "<p role='alert'>The Core did not return the changes. The list may have changed: <a href='/changes'>read it again</a>.</p>"
    summary = reply["summary"]
    state = summary.get("state")
    counts = summary.get("counts") or {}
    if state == "no_baseline":
        lead = "<p>You have not marked anything as seen yet, so there is nothing to compare with. Mark this as seen to start.</p>"
    else:
        lead = (
            f"<p>Since you last marked as seen ({_e(summary.get('since'))}): {_e(counts.get('added', 0))} added, "
            f"{_e(counts.get('edited', 0))} edited, {_e(counts.get('removed', 0))} removed. Read at {_e(summary.get('as_of'))}.</p>"
        )
        if state == "no_changes":
            lead += "<p role='status'>No changes.</p>"
    unchecked = ", ".join(_e(name) for name in summary.get("not_checked") or [])
    if unchecked:
        lead += f"<p>Not checked (not allowed, or not fully indexed): {unchecked}.</p>"
    lead += "<p><small>Files are compared as the index last took them in. After changing files, press Index now on the home page.</small></p>"
    if reply.get("next_page"):
        action = f"<p><a href='/changes?cursor={_e(reply['next_page'])}'>Next page</a> (mark as seen is on the last page)</p>"
    else:
        fields = _hidden(through_seq=summary.get("through_seq"), sources_digest=summary.get("sources_digest"), seen_receipt=reply.get("seen_receipt") or "")
        action = f"<form method='post' action='/changes/seen'>{fields}<button type='submit'>Mark as seen</button></form>"
    return _status(notice) + lead + _change_rows(summary, folder) + action


def changes_page(link: Any, folder: Path | None, cursor: str = "", notice: str = "") -> bytes:
    """UC-005: what was added, edited or removed since the owner last marked it seen, one Core page at a time."""
    if link is None:
        return _not_connected("What changed?")
    return _page("What changed?", _changes_body(link, folder, cursor, notice))


def _mark_seen(link: Any, form: dict[str, str], folder: Path | None) -> bytes:
    position, receipt = form.get("through_seq", ""), form.get("seen_receipt", "")
    reply = None
    if position.isascii() and position.isdigit():
        body = {"through_seq": int(position), "sources_digest": form.get("sources_digest", ""), "seen_receipt": receipt}
        reply = link.post(SEEN_PATH, body)
    notice = "Marked as seen." if reply is not None else "Not marked: something changed since this list was read, or the Core refused. Read it again."
    return changes_page(link, folder, "", notice)


def _listing(link: Any, query: str, view: str) -> dict[str, Any] | None:
    return link.post(CONVERSATIONS_SEARCH, {"query": query, "view": view})


def _change_form(task_id: str, change: str, label: str, view: str) -> str:
    return f"<form method='post' action='/history/change'>{_hidden(task_id=task_id, change=change, view=view)}<button type='submit'>{label}</button></form>"


def _conversation(item: dict[str, Any], view: str, query: str) -> str:
    task_id = str(item.get("task_id"))
    marks = " · ".join(word for word, on in (("Pinned", item.get("pinned")), ("Archived", item.get("archived"))) if on)
    pin = _change_form(task_id, "unpin", "Unpin", view) if item.get("pinned") else _change_form(task_id, "pin", "Pin", view)
    archive = _change_form(task_id, "unarchive", "Unarchive", view) if item.get("archived") else _change_form(task_id, "archive", "Archive", view)
    delete = f"<form method='post' action='/history/delete'>{_hidden(task_id=task_id, query=query, view=view)}<button type='submit'>Delete…</button></form>"
    return (
        f"<li><a href='/home?task={_e(task_id)}'>{_e(item.get('question'))}</a> <small>{_e(item.get('created_at'))} · {_e(item.get('state'))} · "
        f"{_e(ANSWER_WORDS.get(str(item.get('answer')), 'unknown'))}{' · ' + _e(marks) if marks else ''}</small>{pin}{archive}{delete}</li>"
    )


def history_page(link: Any, query: str = "", view: str = "active", notice: str = "") -> bytes:
    """UC-031: the Core's own history of past questions; nothing is kept or made up by the website."""
    if link is None:
        return _not_connected("Past questions")
    view = view if view in VIEWS else "active"
    options = "".join(
        f"<option value='{v}'{' selected' if v == view else ''}>{label}</option>" for v, label in zip(VIEWS, ("Not archived", "Archived", "All"), strict=True)
    )
    search_form = (
        "<form method='post' action='/history/search'>"
        f"<label>Words in the question <input name='query' maxlength='200' value='{_e(query)}'></label> "
        f"<label>Show <select name='view'>{options}</select></label> <button type='submit'>Search</button></form>"
    )
    reply = _listing(link, query[:200], view)
    if reply is None:
        return _page("Past questions", _status(notice) + search_form + "<p role='alert'>The Core did not return the history.</p>")
    retention = RETENTION.get(str(reply.get("retention")), "The Core did not say how long questions are kept.")
    rows = "".join(_conversation(item, view, query) for item in reply.get("items") or [] if isinstance(item, dict))
    listing = f"<ul>{rows}</ul>" if rows else "<p role='status'>No past questions here.</p>"
    more = "<p>There are more; search to narrow the list.</p>" if reply.get("more") else ""
    return _page("Past questions", f"{_status(notice)}<p>{_e(retention)}</p>{search_form}{listing}{more}")


def _find(link: Any, task_id: str, query: str, view: str) -> dict[str, Any] | None:
    reply = _listing(link, query[:200], view if view in VIEWS else "all")  # the list the owner chose it from
    return next((i for i in (reply or {}).get("items") or [] if i.get("task_id") == task_id), None)


def _ask_delete(link: Any, task_id: str, query: str, view: str) -> bytes:
    """Step one: the Core holds the deletion for approval. Nothing is deleted and the page shows the exact question that would be."""
    item = _find(link, task_id, query, view)
    if item is None:
        return history_page(link, notice="That question was not found. Nothing was deleted.")
    held = link.post(CONVERSATIONS_CHANGE, {"task_id": task_id, "change": "delete"}) or {}
    if held.get("status") != "needs_approval" or not held.get("approval_id"):
        return history_page(link, notice="Not deleted: the Core refused. A question still running must be stopped first.")
    record = link.task(task_id, "") or {}
    question = record.get("objective") or item.get("question")
    hidden = _hidden(task_id=task_id, approval_id=held["approval_id"], query=query, view=view)
    body = (
        "<p>Delete this question and its answer for good? It cannot be undone.</p>"
        f"<blockquote style='white-space: pre-wrap'>{_e(question)}</blockquote>"
        f"<form method='post' action='/history/delete/approve'>{hidden}<button type='submit'>Approve and delete</button></form>"
        f"<form method='post' action='/history/delete/keep'>{hidden}<button type='submit'>Keep it</button></form>"
    )
    return _page("Delete a past question", body)


def _decide_delete(link: Any, form: dict[str, str], *, approve: bool) -> bytes:
    """Step two, the owner's button. Only a pending conversation deletion for exactly this id is decided here, never another action's approval."""
    task_id, approval = form.get("task_id", ""), form.get("approval_id", "")
    review = link.post(REVIEW, {"approval_id": approval}) or {}
    if review.get("action") != "conversation.erase" or (review.get("outcome") or {}).get("exact_payload") != {"task_id": task_id}:
        return history_page(link, notice="Nothing was deleted: that approval is not waiting for this question.")
    if not approve:
        link.post(APPROVE, {"approval_id": approval, "decision": "decline"})
        return history_page(link, notice="Kept. Nothing was deleted.")
    if not (link.post(APPROVE, {"approval_id": approval}) or {}).get("granted"):
        return history_page(link, notice="Nothing was deleted: the approval was not granted.")
    result = link.post(CONVERSATIONS_CHANGE, {"task_id": task_id, "change": "delete", "approval_id": approval}) or {}
    return history_page(link, notice="Deleted." if result.get("deleted") is True else "The deletion was not confirmed. Check the list.")


def handle(path: str, form: dict[str, str], link: Any, folder: Path | None) -> bytes:
    """One of the POST forms of the "what changed" and past-question pages."""
    if link is None:
        return _not_connected("Atlas")
    if path == "/changes/seen":
        return _mark_seen(link, form, folder)
    return _history_post(path, form, link)


def _history_post(path: str, form: dict[str, str], link: Any) -> bytes:
    view, task_id = form.get("view", "active"), form.get("task_id", "")
    if path == "/history/search":
        return history_page(link, form.get("query", "").strip(), view)
    if not _TASK.fullmatch(task_id):
        return history_page(link, notice="That question was not found. Nothing was changed.")
    if path == "/history/delete":
        return _ask_delete(link, task_id, form.get("query", ""), view)
    if path in ("/history/delete/approve", "/history/delete/keep"):
        return _decide_delete(link, form, approve=path.endswith("approve"))
    change = form.get("change", "")
    reply = link.post(CONVERSATIONS_CHANGE, {"task_id": task_id, "change": change}) if change in MARKS else None
    return history_page(link, view=view, notice=MARKS[change] if reply is not None else "The Core did not make that change.")


STATE_WORDS = {
    "available": "Available",
    "on": "On",
    "connected": "Connected",
    "off": "Off",
    "not_connected": "Not connected",
    "needs_attention": "Needs attention",
    "not_installed": "Not installed",
    "not_set_up": "Not set up",
    "not_built": "Not built",
}
KIND_TITLES = {
    "source": "Your sources",
    "records": "Your records",
    "connector": "Connections",
    "research": "Public web search",
    "browser": "Page reading",
    "model": "Local models",
    "action": "Actions",
    "feature": "Features",
    "future": "Not built yet",
}


def capabilities_page(link: Any) -> bytes:
    """UC-032: the Core's capability registry, with each entry's actual state."""
    title = "What can Atlas do?"
    if link is None:
        return _not_connected(title)
    reply = link.fetch(CAPABILITIES_PATH)
    if reply is None or not isinstance(reply.get("capabilities"), list):
        return _page(title, "<p role='alert'>The Core did not return what it can do, so nothing is claimed here.</p>")
    groups: dict[str, list[str]] = {}
    for entry in reply["capabilities"]:
        state = str(entry.get("state"))
        asks = " · asks you first" if entry.get("asks_first") else ""
        groups.setdefault(str(entry.get("kind")), []).append(
            f"<li>{_e(str(entry.get('id')).replace('_', ' '))}: <strong>{_e(STATE_WORDS.get(state, state.replace('_', ' ')))}</strong>{asks}</li>"
        )
    order = [*KIND_TITLES, *(kind for kind in groups if kind not in KIND_TITLES)]
    body = "".join(f"<h2>{_e(KIND_TITLES.get(kind, kind))}</h2><ul>{''.join(groups[kind])}</ul>" for kind in order if kind in groups)
    lead = "<p>This is what the Core reports now. Only entries marked Available, On or Connected work.</p>"
    return _page(title, lead + body)
