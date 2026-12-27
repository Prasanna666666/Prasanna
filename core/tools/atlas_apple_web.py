"""The Reminders and Notes page of the local website (APL-01): add a reminder or a note in the owner's Apple apps, mark a synced reminder
done, add text to a synced note, and undo each.

The website never talks to Reminders or Notes. It asks the Core, through the signed link, to run one of the four Apple actions through the
Action Gateway; the gateway records each one and can undo it. These are the owner's own data, so no approval is asked (PRD 4.4). The
reminders and notes listed come from the last Apple sync in the documents folder, with the id the Mac uses for each; an item without one
is not offered. Everything shown is escaped."""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from pathlib import Path
from typing import Any

from atlas_shell import PLUG, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core.apple_sources import ITEM_ID, NOTE_ID_PREFIX, NOTES_FOLDER, REMINDERS_FILE, SUBFOLDER

Run = Callable[[str, dict[str, Any]], dict[str, Any] | None]
Undo = Callable[[str], dict[str, Any] | None]

MAX_TITLE = 200  # the gateway's limits (apple_actions.py); longer text is refused there, never cut here
MAX_TEXT = 20_000
SHOWN = 50  # open reminders and notes listed on the page
# the note form: MAX_TEXT characters (at most 4 bytes each, 12 once percent-encoded) plus the other fields; the website's default form limit is 4,096
MAX_FORM_BYTES = 256 * 1024
MAX_FILE = 2_000_000  # an export file larger than this is not read by the page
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


def _notice(result: dict[str, Any] | None, done: str) -> str:
    if result is None:  # no reply: the action may still have run, so the page must not say that nothing was changed
        return "<p role='status'>The Core did not answer. The change may or may not have been made; check the list before you try again.</p>"
    if result.get("status") == "done":
        undo = (
            f"<form method='post' action='/apple/undo'><input type='hidden' name='action_id' value='{_text(result.get('action_id', ''))}'>"
            "<button type='submit'>Undo</button></form>"
        )
        return f"<p role='status'>{_text(done)}</p>{undo}"
    if result.get("status") == "undone":
        return "<p role='status'>Undone: it is back as it was.</p>"
    return "<p role='status'>It could not be done. Nothing was changed.</p>"


def _unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            out.append("\n" if value[i + 1] in "nN" else value[i + 1])
            i += 2
            continue
        out.append(value[i])
        i += 1
    return "".join(out)


def open_reminders(docs: Path | None) -> list[dict[str, str]]:
    """The not-yet-done reminders in the last Apple sync (Apple/reminders.ics in the documents folder), each with the id the driver uses.
    A reminder without an Apple id (an older sync) is not offered, so nothing is ever sent for an item the Mac cannot find."""
    path = None if docs is None else docs / SUBFOLDER / REMINDERS_FILE
    if path is None or not path.is_file() or path.stat().st_size > MAX_FILE:
        return []
    found: list[dict[str, str]] = []
    item: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line == "BEGIN:VTODO":
            item = {}
        elif line == "END:VTODO":
            if ITEM_ID.fullmatch(item.get("UID", "")) and item.get("STATUS") != "COMPLETED":
                found.append({"id": item["UID"], "title": _unescape(item.get("SUMMARY", "")), "list": _unescape(item.get("CATEGORIES", ""))})
        elif ":" in line:
            key, _, value = line.partition(":")
            item[key.split(";")[0]] = value
    return found[: SHOWN + 1]  # one more than shown, so the page can say that there are more


def synced_notes(docs: Path | None) -> list[dict[str, str]]:
    """The notes in the last Apple sync (Apple/notes/*.txt), each with the id the driver uses; a note without one is not offered."""
    folder = None if docs is None else docs / SUBFOLDER / NOTES_FOLDER
    if folder is None or not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.txt")):
        if path.is_symlink() or path.stat().st_size > MAX_FILE:
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        note_id = lines[-1].removeprefix(NOTE_ID_PREFIX) if lines and lines[-1].startswith(NOTE_ID_PREFIX) else ""
        if ITEM_ID.fullmatch(note_id):
            found.append({"id": note_id, "title": lines[0]})
    return found[: SHOWN + 1]


def _reminder_row(item: dict[str, str]) -> str:
    return (
        f"<li>{_text(item['title'])}"
        + (f" ({_text(item['list'])})" if item["list"] else "")
        + f"<form method='post' action='/apple/done'><input type='hidden' name='id' value='{_text(item['id'])}'><button type='submit'>Done</button></form></li>"
    )


def _note_row(item: dict[str, str]) -> str:
    return (
        f"<li>{_text(item['title'])}<form method='post' action='/apple/append'><input type='hidden' name='id' value='{_text(item['id'])}'>"
        f"<label>Add text <input name='text' required maxlength='{MAX_TEXT}'></label><button type='submit'>Add</button></form></li>"
    )


def apple_page(connected: bool, notice: str = "", docs: Path | None = None) -> bytes:
    """Return the Apple page, with the reminder form only when Apple is connected."""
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
        reminder_items, note_items = open_reminders(docs), synced_notes(docs)
        reminders = "".join(_reminder_row(item) for item in reminder_items[:SHOWN])
        notes = "".join(_note_row(item) for item in note_items[:SHOWN])
        listed = (f"<h2>Open reminders</h2><ul>{reminders}</ul>" if reminders else "") + (f"<h2>Notes</h2><ul>{notes}</ul>" if notes else "")
        if len(reminder_items) > SHOWN or len(note_items) > SHOWN:
            listed += f"<p>Only the first {SHOWN} reminders and {SHOWN} notes from the last sync are listed here.</p>"
        body = f"{notice}<p>Each one can be undone. Nothing is deleted from here. The lists are from the last sync of your Mac.</p>{reminder}{note}{listed}"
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
        return _notice(run("apple_reminders.create", payload), "Reminder added.")
    payload = {"title": form.get("title", ""), "body": form.get("body", "")}
    return _notice(run("apple_notes.create", payload), "Note added.")


def change(run: Run | None, kind: str, form: dict[str, str]) -> str:
    """Mark a synced reminder done ("done") or add text to a synced note ("append"), through the Core. The id must have the Apple shape."""
    if run is None:
        return _notice(None, "")
    item_id = form.get("id", "")
    if not ITEM_ID.fullmatch(item_id):
        return "<p role='status'>That item is not in the last sync. Nothing was changed.</p>"
    if kind == "done":
        return _notice(run("apple_reminders.complete", {"id": item_id, "done": True}), "Reminder marked done.")
    text = form.get("text", "")
    if not text.strip() or len(text) > MAX_TEXT:
        return "<p role='status'>Please type the text to add (up to 20,000 characters).</p>"
    return _notice(run("apple_notes.append", {"id": item_id, "text": text}), "Text added to the note.")


def undo(run_undo: Undo | None, form: dict[str, str]) -> str:
    """Run the undo for a user action and return the notice text shown on the page."""
    if run_undo is None:
        return _notice(None, "")
    result = run_undo(form.get("action_id", "")[:16])
    return _notice({**result, "status": "undone"} if result and result.get("status") in {"undone", "done"} else result, "")
