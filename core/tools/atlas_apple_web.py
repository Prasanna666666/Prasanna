"""The Reminders and Notes page of the local website (APL-01): add a reminder or a note in the owner's Apple apps, and undo it.

The website never talks to Reminders or Notes. It asks the Core, through the signed link, to run `apple_reminders.create` or
`apple_notes.create` through the Action Gateway; the gateway records each one and can undo it. These are the owner's own data, so no
approval is asked (PRD 4.4). Only these two actions can be sent from here. Everything shown is escaped.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from typing import Any

from atlas_shell import PLUG, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

Run = Callable[[str, dict[str, str]], dict[str, Any] | None]
Undo = Callable[[str], dict[str, Any] | None]

MAX_TITLE = 200  # the gateway's limits (apple_actions.py); longer text is refused there, never cut here
NOT_CONNECTED = empty_state(
    "Reminders and Notes are not connected",
    "Start the site with the Core connection (see the README) to add reminders and notes.",
    "/home",
    "Back to home",
    PLUG,
)
_REASONS = {"bad_argument": "Please give a title (up to 200 characters)."}


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _form(target: str, legend: str, fields: str, button: str) -> str:
    return f"<form method='post' action='{target}'><fieldset><legend>{legend}</legend>{fields}<button type='submit'>{button}</button></fieldset></form>"


def _notice(result: dict[str, Any] | None, what: str) -> str:
    if result is None:
        return "<p role='status'>The Core did not answer. Nothing was changed.</p>"
    if result.get("status") == "done":
        undo = (
            f"<form method='post' action='/apple/undo'><input type='hidden' name='action_id' value='{_text(result.get('action_id', ''))}'>"
            "<button type='submit'>Undo</button></form>"
        )
        return f"<p role='status'>{_text(what)} added.</p>{undo}"
    if result.get("status") == "undone":
        return f"<p role='status'>{_text(what)} removed again.</p>"
    return "<p role='status'>It could not be done. Nothing was changed.</p>"


def apple_page(connected: bool, notice: str = "") -> bytes:
    if not connected:
        body = NOT_CONNECTED
    else:
        reminder = _form(
            "/apple/reminder",
            "Add a reminder",
            f"<label>Title <input name='title' required maxlength='{MAX_TITLE}'></label><label>List <input name='list' placeholder='Reminders'></label>",
            "Add reminder",
        )
        note = _form(
            "/apple/note",
            "Add a note",
            f"<label>Title <input name='title' required maxlength='{MAX_TITLE}'></label><label>Text <textarea name='body'></textarea></label>",
            "Add note",
        )
        body = f"{notice}<p>Each one can be undone. Nothing is deleted from here.</p>{reminder}{note}"
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Reminders and Notes</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('home')}<h1>Reminders and Notes</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def add(run: Run | None, kind: str, form: dict[str, str]) -> str:
    """Send one create through the Core and return the notice to show. kind is "reminder" or "note"."""
    if run is None:
        return _notice(None, "")
    if not form.get("title", "").strip() or len(form.get("title", "")) > MAX_TITLE:
        return f"<p role='status'>{_REASONS['bad_argument']}</p>"  # checked here: the Core reports a refused action only as failed
    if kind == "reminder":
        payload = {"title": form.get("title", ""), **({"list": form["list"]} if form.get("list", "").strip() else {})}
        return _notice(run("apple_reminders.create", payload), "Reminder")
    payload = {"title": form.get("title", ""), "body": form.get("body", "")}
    return _notice(run("apple_notes.create", payload), "Note")


def undo(run_undo: Undo | None, form: dict[str, str]) -> str:
    if run_undo is None:
        return _notice(None, "")
    result = run_undo(form.get("action_id", "")[:16])
    return _notice({**result, "status": "undone"} if result and result.get("status") in {"undone", "done"} else result, "It was")
