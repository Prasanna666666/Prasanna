"""The website's UC-024 page: the owner records dates and preferences, sees open commitments and held records, reschedules,
closes one-offs, and views, opens and discards drafts. Nothing here sends a message; every action is a signed owner call
to the Core (`post` / `fetch`), and the Core holds the rules.

Owner decisions (22 Dec 2026): a draft list shows subject, recipients, linked commitment and status only; the body is shown
only after the owner opens one draft. A reschedule is one atomic Core operation.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]
Fetch = Callable[[str], dict[str, Any] | None]

MAX_FORM_BYTES = 128 * 1024  # a 10000-character draft body, percent-encoded, plus the other fields
LIST_PATH = "/v1/occasions"
DRAFTS_PATH = "/v1/occasions/drafts"
DATE_PATH = "/v1/occasions/date"
PREFERENCE_PATH = "/v1/occasions/preference"
DONE_PATH = "/v1/occasions/done"
RESCHEDULE_PATH = "/v1/occasions/reschedule"
DRAFT_PATH = "/v1/occasions/draft"
DRAFT_OPEN_PATH = "/v1/occasions/draft/open"
DRAFT_DISCARD_PATH = "/v1/occasions/draft/discard"
HELD_DISCARD_PATH = "/v1/occasions/held/discard"
DRAFT_EDIT_PATH = "/v1/occasions/draft/edit"
REPAIR_PATH = "/v1/occasions/held/repair"
APPROVE_PATH = "/v1/actions/approve"
PREFERENCES_PATH = "/v1/occasions/preferences"
READ_PATHS = frozenset({LIST_PATH, DRAFTS_PATH, PREFERENCES_PATH})
POST_PATHS = frozenset(
    {
        DATE_PATH,
        PREFERENCE_PATH,
        DONE_PATH,
        RESCHEDULE_PATH,
        DRAFT_PATH,
        DRAFT_OPEN_PATH,
        DRAFT_DISCARD_PATH,
        HELD_DISCARD_PATH,
        DRAFT_EDIT_PATH,
        REPAIR_PATH,
        APPROVE_PATH,
    }
)
ROUTES = frozenset({"/occasions"})


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def too_large_page(post: Post | None, fetch: Fetch | None) -> bytes:
    """A form that is too large (or empty) is refused in plain words; nothing is sent to the Core."""
    return page(post, fetch, "That form is empty or too large. Shorten the text and try again; nothing was saved.")


def _notice(text: str) -> str:
    return f"<p class='notice' role='status'>{_e(text)}</p>" if text else ""


def _field(name: str, label: str, kind: str = "text", value: str = "", extra: str = "") -> str:
    return f"<label>{_e(label)}<input name='{_e(name)}' type='{kind}' value='{_e(value)}' {extra}></label>"


def _form(action: str, fields: str, button: str, cls: str = "") -> str:
    return f"<form method='post' action='{_e(action)}' class='{_e(cls)}'>{fields}<button class='btn' type='submit'>{_e(button)}</button></form>"


def _commitments(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<p class='empty'>No open commitments in the next 30 days.</p>"
    items = []
    for row in rows:
        when = "overdue" if row.get("overdue") else f"{row.get('days_left')} day(s) left"
        items.append(
            "<li class='row'>"
            f"<strong>{_e(row.get('person'))}</strong> &middot; {_e(row.get('kind'))} &middot; {_e(row.get('due_on'))} ({_e(when)})"
            + _form(
                RESCHEDULE_PATH,
                f"<input type='hidden' name='memory_id' value='{_e(row.get('memory_id'))}'>"
                f"<input type='hidden' name='expected_version' value='{_e(row.get('version'))}'>" + _field("on", "New date", "date"),
                "Reschedule",
                "inline",
            )
            + _form(DONE_PATH, f"<input type='hidden' name='memory_id' value='{_e(row.get('memory_id'))}'>", "Close (one-off)", "inline")
            + "</li>"
        )
    return "<ul class='list'>" + "".join(items) + "</ul>"


def _commitment_select(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<p class='empty'>No open commitment to draft for.</p>"
    options = "".join(
        f"<option value='{_e(row.get('memory_id'))}'>{_e(row.get('person'))} &middot; {_e(row.get('kind'))} &middot; {_e(row.get('due_on'))}</option>"
        for row in rows
    )
    return f"<label>Commitment<select name='memory_id'>{options}</select></label>"


def _preferences(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<p class='empty'>No preferences recorded.</p>"
    items = [f"<li class='row'><strong>{_e(r.get('person'))}</strong> &middot; {_e(r.get('text'))} <code>{_e(r.get('memory_id'))}</code></li>" for r in rows]
    return "<ul class='list'>" + "".join(items) + "</ul>"


def _repair_form(h: dict[str, Any]) -> str:
    """Repair one held record in place: the owner gives the person, kind and date, and the version the record had when read."""
    fields = (
        f"<input type='hidden' name='memory_id' value='{_e(h.get('memory_id'))}'>"
        + _field("expected_version", "Expected version", "number", value=str(h.get("version") or ""))
        + _field("person", "Person")
        + _field("kind", "Occasion (for example birthday)")
        + _field("on", "Date", "date")
        + "<label><input type='checkbox' name='yearly' value='true' checked> Every year</label>"
    )
    return _form(REPAIR_PATH, fields, "Repair", "inline")


def _held(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<p class='empty'>Nothing is held back.</p>"
    items = [
        "<li class='row'>"
        f"Held record <code>{_e(h.get('memory_id'))}</code>: {_e('its text no longer matches its date' if h.get('reason') == 'edited' else 'its saved details are not valid')}."
        + _form(HELD_DISCARD_PATH, f"<input type='hidden' name='memory_id' value='{_e(h.get('memory_id'))}'>", "Remove", "inline")
        + _repair_form(h)
        + "</li>"
        for h in rows
    ]
    return "<ul class='list'>" + "".join(items) + "</ul>"


def _drafts(rows: list[dict[str, Any]], opened: dict[str, Any] | None) -> str:
    if not rows:
        return "<p class='empty'>No drafts. Nothing has been sent.</p>"
    items = []
    for row in rows:
        to = ", ".join(row.get("to", []))
        items.append(
            "<li class='row'>"
            f"<strong>{_e(row.get('subject'))}</strong> to {_e(to)} &middot; for {_e(row.get('for'))} &middot; draft, not sent"
            + ("" if row.get("link", "current") == "current" else " &middot; <em>its commitment is no longer open (closed or replaced)</em>")
            + _form(DRAFT_OPEN_PATH, f"<input type='hidden' name='draft_id' value='{_e(row.get('draft_id'))}'>", "Open", "inline")
            + _form(DRAFT_DISCARD_PATH, f"<input type='hidden' name='draft_id' value='{_e(row.get('draft_id'))}'>", "Discard", "inline")
            + "</li>"
        )
    view = ""
    if opened is not None:
        view = (
            "<section class='card'><h3>Draft (not sent)</h3>"
            f"<p><strong>{_e(opened.get('subject'))}</strong> to {_e(', '.join(opened.get('to', [])))}</p>"
            f"<pre class='draft-body'>{_e(opened.get('body'))}</pre>"
            + _form(
                DRAFT_EDIT_PATH,
                f"<input type='hidden' name='draft_id' value='{_e(opened.get('draft_id'))}'>"
                + _field("to", "Recipient email", value=", ".join(opened.get("to", [])))
                + _field("subject", "Subject", value=opened.get("subject", ""))
                + f"<label>Body<textarea name='body' rows='6'>{_e(opened.get('body'))}</textarea></label>",
                "Save draft (not sent)",
            )
            + "</section>"
        )
    return "<ul class='list'>" + "".join(items) + "</ul>" + view


RETRY_DONE, RETRY_HELD = "done", "held"  # what Continue retries once the owner has granted the approval


def _approval_card(pending: dict[str, Any]) -> str:
    """An action that erases memory and needs approval: Continue grants the approval, then retries the same action once with it."""
    if not pending.get("approval_id"):
        return ""
    what = (
        "Removing this held record erases its memory, which needs your approval. Nothing has been removed yet."
        if pending.get("retry") == RETRY_HELD
        else "Closing this one-off erases its memory, which needs your approval. Nothing has been closed or erased yet."
    )
    return (
        "<section class='card'><h2>Approval required</h2>"
        f"<p>{what}</p>"
        + _form(
            APPROVE_PATH,
            f"<input type='hidden' name='memory_id' value='{_e(pending.get('memory_id'))}'>"
            f"<input type='hidden' name='approval_id' value='{_e(pending.get('approval_id'))}'>"
            f"<input type='hidden' name='retry' value='{_e(pending.get('retry') or RETRY_DONE)}'>",
            "Continue approval",
        )
        + "</section>"
    )


def page(post: Post | None, fetch: Fetch | None, notice: str = "", opened: dict[str, Any] | None = None, pending: dict[str, Any] | None = None) -> bytes:
    """Render the dates and commitments page from the posted and fetched data."""
    if post is None or fetch is None:
        body = "<h1>Dates and commitments</h1><p class='notice'>Sign in to the Core to use this page. Nothing is saved until the Core is connected.</p>"
        return _wrap(body)
    listing = fetch(LIST_PATH)
    drafts = fetch(DRAFTS_PATH)
    preferences = fetch(PREFERENCES_PATH)
    if listing is None or drafts is None or preferences is None:
        return _wrap(
            _notice(notice)
            + "<h1>Dates and commitments</h1><p class='notice'>The Core did not answer. Nothing is shown as empty; try again once the Core is running.</p>"
        )
    today = listing.get("today", "")
    commitments = listing.get("commitments", [])
    body = (
        _notice(notice)
        + f"<header class='content-head'><h1>Dates and commitments</h1><p class='lead'>Today is {_e(today)}. Nothing here is sent to anyone.</p></header>"
        + (_approval_card(pending) if pending else "")
        + "<section class='card'><h2>Record a date</h2>"
        + _form(
            DATE_PATH,
            _field("person", "Person")
            + _field("kind", "Occasion (for example birthday)")
            + _field("on", "Date", "date")
            + "<label><input type='checkbox' name='yearly' value='true' checked> Every year</label>",
            "Save date",
        )
        + "</section>"
        + "<section class='card'><h2>Record a preference</h2>"
        + _form(PREFERENCE_PATH, _field("person", "Person") + _field("preference", "Preference (your words)"), "Save preference")
        + "</section>"
        + "<section class='card'><h2>Recorded preferences</h2>"
        + _preferences(preferences.get("preferences", []))
        + "</section>"
        + "<section class='card'><h2>Open commitments</h2>"
        + _commitments(commitments)
        + "</section>"
        + "<section class='card'><h2>Held records</h2>"
        + _held(listing.get("held", []))
        + "</section>"
        + "<section class='card'><h2>Draft a message (not sent)</h2>"
        + _form(
            DRAFT_PATH,
            _commitment_select(commitments)
            + _field("to", "Recipient email")
            + _field("subject", "Subject")
            + "<label>Body<textarea name='body' rows='4'></textarea></label>",
            "Keep draft",
        )
        + "</section>"
        + "<section class='card'><h2>Drafts</h2>"
        + _drafts(drafts.get("drafts", []), opened)
        + "</section>"
    )
    return _wrap(body)


def _wrap(body: str) -> bytes:
    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas dates</title><style>{_CSS}</style></head><body>" + open_shell("occasions") + body + close_shell() + "</body></html>"
    )
    return doc.encode("utf-8")


def handle(path: str, form: dict[str, str], post: Post | None, fetch: Fetch | None) -> tuple[int, bytes]:
    """A POST from the page: one signed Core call, then the page again with the Core's answer. Nothing is sent."""
    if post is None:
        return 200, page(None, None)
    if path not in POST_PATHS:
        return 404, b"Not found"
    body = _body(path, form)
    if body is None:
        return 200, page(post, fetch, "That form is not complete or not valid. Check the fields and try again.")
    if path == APPROVE_PATH:
        return 200, _approve_then_close(post, fetch, body)
    answer = post(path, body)
    if answer is None:
        return 200, page(post, fetch, "The Core did not accept that. Nothing was changed.")
    return 200, _answered(path, answer, post, fetch, body)


def _approve_then_close(post: Post, fetch: Fetch, body: dict[str, Any]) -> bytes:
    """UC-024 Continue: the owner's grant of the approval the Core issued, then one retry of the same close with that approval."""
    granted = post(APPROVE_PATH, {"approval_id": body["approval_id"]})
    if granted is None or granted.get("granted") is not True:
        return page(post, fetch, "The Core did not grant that approval. Nothing has been closed or erased yet.")
    retry_path = HELD_DISCARD_PATH if body.get("retry") == RETRY_HELD else DONE_PATH
    close = {"memory_id": body["memory_id"], "approval_id": body["approval_id"]}
    answer = post(retry_path, close)
    if answer is None:
        return page(post, fetch, "The Core did not accept that. Nothing was changed.")
    return _answered(retry_path, answer, post, fetch, close)


APPROVAL_NOTICE = "Approval is required before this one-off is closed. Nothing has been closed or erased yet."


def _answered(path: str, answer: dict[str, Any], post: Post, fetch: Fetch, body: dict[str, Any] | None = None) -> bytes:
    if path == DRAFT_OPEN_PATH:
        return page(post, fetch, "Draft opened. It has not been sent.", opened=answer)
    if path == DRAFT_EDIT_PATH:
        return page(post, fetch, "Draft saved. It has not been sent.", opened=answer)
    if path in (DONE_PATH, HELD_DISCARD_PATH) and answer.get("status") == "needs_approval":
        retry = RETRY_HELD if path == HELD_DISCARD_PATH else RETRY_DONE
        pending = {"memory_id": (body or {}).get("memory_id", ""), "approval_id": answer.get("approval_id"), "retry": retry}
        notice = APPROVAL_NOTICE if retry == RETRY_DONE else "Approval is required before this held record is removed. Nothing has been removed yet."
        return page(post, fetch, notice, pending=pending)
    return page(post, fetch, _done_text(path, answer))


REQUIRED = {
    DATE_PATH: ("person", "kind", "on"),
    PREFERENCE_PATH: ("person", "preference"),
    DONE_PATH: ("memory_id",),
    RESCHEDULE_PATH: ("memory_id", "on", "expected_version"),
    DRAFT_PATH: ("memory_id", "to", "subject"),
    DRAFT_OPEN_PATH: ("draft_id",),
    DRAFT_DISCARD_PATH: ("draft_id",),
    HELD_DISCARD_PATH: ("memory_id",),
    DRAFT_EDIT_PATH: ("draft_id", "to", "subject"),
    REPAIR_PATH: ("memory_id", "expected_version", "person", "kind", "on"),
    APPROVE_PATH: ("approval_id", "memory_id"),
}


def _recipients(text: str) -> list[str]:
    """The recipient field as the list the Core takes: comma-separated addresses, each one trimmed; empty entries are dropped."""
    addresses = [part.strip() for part in text.split(",")]
    if not any(addresses):
        raise ValueError("no recipient")
    return [address for address in addresses if address]


BUILDERS = {
    DATE_PATH: lambda g, f: {"person": g["person"], "kind": g["kind"].lower().replace(" ", "_"), "on": g["on"], "yearly": f.get("yearly") == "true"},
    PREFERENCE_PATH: lambda g, f: {"person": g["person"], "preference": g["preference"]},
    RESCHEDULE_PATH: lambda g, f: {"memory_id": g["memory_id"], "on": g["on"], "expected_version": int(g["expected_version"])},
    DRAFT_PATH: lambda g, f: {"memory_id": g["memory_id"], "to": _recipients(g["to"]), "subject": g["subject"], "body": f.get("body", "")},
    DRAFT_EDIT_PATH: lambda g, f: {"draft_id": g["draft_id"], "to": _recipients(g["to"]), "subject": g["subject"], "body": f.get("body", "")},
    DRAFT_OPEN_PATH: lambda g, f: {"draft_id": g["draft_id"]},
    DRAFT_DISCARD_PATH: lambda g, f: {"draft_id": g["draft_id"]},
    DONE_PATH: lambda g, f: {"memory_id": g["memory_id"], **({"approval_id": g["approval_id"]} if g.get("approval_id") else {})},
    REPAIR_PATH: lambda g, f: {
        "memory_id": g["memory_id"],
        "expected_version": int(g["expected_version"]),
        "person": g["person"],
        "kind": g["kind"].lower().replace(" ", "_"),
        "on": g["on"],
        "yearly": f.get("yearly") == "true",
    },
    APPROVE_PATH: lambda g, f: {"approval_id": g["approval_id"], "memory_id": g["memory_id"], "retry": g.get("retry") or RETRY_DONE},
}


def _body(path: str, form: dict[str, str]) -> dict[str, Any] | None:
    """The Core's request body for one form, or None when a required field is empty (then nothing is sent)."""
    get = {k: (v or "").strip() for k, v in form.items()}
    if any(not get.get(name) for name in REQUIRED[path]):
        return None
    build = BUILDERS.get(path, lambda g, f: {"memory_id": g["memory_id"]})
    try:
        return build(get, form)
    except ValueError:
        return None


def _done_text(path: str, answer: dict[str, Any]) -> str:
    messages = {
        DATE_PATH: "Date saved.",
        PREFERENCE_PATH: "Preference saved.",
        DONE_PATH: "Done." if answer.get("closed") else "A yearly date stays on the list.",
        RESCHEDULE_PATH: "Moved to the new date.",
        DRAFT_PATH: "Draft kept. It has not been sent.",
        DRAFT_DISCARD_PATH: "Draft discarded. Nothing was sent.",
        HELD_DISCARD_PATH: "Held record removed." if answer.get("discarded") else "Nothing was removed.",
        REPAIR_PATH: "Held record repaired.",
    }
    return messages.get(path, "Saved.")
