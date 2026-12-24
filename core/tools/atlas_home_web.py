"""The home page of the local website: the chat only. The question box, the answer above it, and the Internet and Index buttons
(the Internet one only when the Core is connected). Everything shown is escaped.
"""

from __future__ import annotations

import re
from html import escape
from typing import Any

from atlas_chat_web import compare_controls, filter_controls
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page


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
    page = (
        "<div class='home'><section class='hero'>"
        "<p class='eyebrow rise'><i></i>On this computer</p>"
        "<h1 class='rise d2'>Ask about <em>your files.</em></h1>"
        f"{alert}{answer}{panel}"
        "<form id='home-ask' class='bar rise d4' method='post' action='/chat' role='form' aria-label='Chat'>"
        f"<input type='text' name='q' value='{_e(draft[:2000])}' aria-label='Ask a question' placeholder='Ask a question, for example: what did the boiler repair cost?'>"
        "<button type='submit'>Ask</button></form>"
        f"{tools}"
        f"<div class='controls'>{switch}{index_button}<a class='btn' href='/goal'>Plan a goal</a><a class='btn' href='/calendar'>Calendar</a><a class='btn' href='/letters'>Read a letter</a></div>"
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
