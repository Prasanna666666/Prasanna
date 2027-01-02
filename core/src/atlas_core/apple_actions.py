"""Create and edit the owner's Apple Reminders and Notes through the Action Gateway (live, like the Mail connector's drafts path).

Actions (all `local_reversible`, so they never prompt: PRD 4.4 lists creating or editing notes and the owner's own reminders as not
approval-bound, and each one has an undo):
  apple_reminders.create   {"title", "list"?, "notes"?}            -> creates a reminder; undo deletes it (a due date is refused until the driver can store one)
  apple_reminders.complete {"id", "done"}                           -> marks a reminder done or not; undo restores the previous state
  apple_notes.create       {"title", "body", "folder"?}            -> creates a note; undo deletes it
  apple_notes.append       {"id", "text"}                          -> adds text to the end of a note; undo restores the previous body

Deletion is not offered here: removing data the owner has written has no reliable undo in this path (PRD 4.4 category 3), so it stays
out until that is decided. The Mac driver runs `osascript` with fixed scripts; every value is passed as a separate argument (`on run
argv`), never placed in a script, so no note or reminder text can change what the script does. Off macOS the driver refuses and nothing
is changed."""

from __future__ import annotations

import subprocess  # nosec B404 - every call uses a fixed argument list, no shell
import sys
from collections.abc import Callable
from typing import Any, Protocol

from .actions import ActionGateway, ActionNotPerformed, ActionSpec

MAX_TITLE_CHARS = 200
MAX_BODY_CHARS = 20_000
MAX_LIST_CHARS = 200
TIMEOUT_SECONDS = 60

REMINDER_CREATE = """
on run argv
  set listName to item 1 of argv
  set titleText to item 2 of argv
  set noteText to item 3 of argv
  tell application "Reminders"
    set theList to list listName
    set r to make new reminder at end of reminders of theList with properties {name:titleText, body:noteText}
    return id of r
  end tell
end run
"""
REMINDER_DONE = """
on run argv
  set theId to item 1 of argv
  set doneFlag to item 2 of argv is "true"
  tell application "Reminders"
    set r to first reminder whose id is theId
    set prior to completed of r
    set completed of r to doneFlag
    return (prior as text)
  end tell
end run
"""
REMINDER_DELETE = """
on run argv
  tell application "Reminders" to delete (first reminder whose id is (item 1 of argv))
end run
"""
NOTE_CREATE = """
on run argv
  set folderName to item 1 of argv
  set titleText to item 2 of argv
  set bodyText to item 3 of argv
  tell application "Notes"
    tell folder folderName to set n to make new note with properties {name:titleText, body:bodyText}
    return id of n
  end tell
end run
"""
NOTE_BODY = """
on run argv
  tell application "Notes" to return body of (first note whose id is (item 1 of argv))
end run
"""
NOTE_SET_BODY = """
on run argv
  tell application "Notes" to set body of (first note whose id is (item 1 of argv)) to (item 2 of argv)
end run
"""
NOTE_DELETE = """
on run argv
  tell application "Notes" to delete (first note whose id is (item 1 of argv))
end run
"""


class AppleDriver(Protocol):
    """Interface to Apple Reminders and Notes for creating, changing, reading and deleting their items."""

    def reminder_create(self, list_name: str, title: str, notes: str) -> str:
        """Create a reminder in the named list and return its item ID."""
        ...

    def reminder_set_done(self, item_id: str, done: bool) -> bool:
        """Set a reminder done state and return its previous state."""
        ...  # returns the previous state

    def reminder_delete(self, item_id: str) -> None:
        """Delete a reminder by its item ID."""
        ...

    def note_create(self, folder: str, title: str, body: str) -> str:
        """Create a note in the named folder and return its item ID."""
        ...

    def note_body(self, item_id: str) -> str:
        """Return the body text of a note."""
        ...

    def note_set_body(self, item_id: str, body: str) -> None:
        """Replace the body text of a note."""
        ...

    def note_delete(self, item_id: str) -> None:
        """Delete a note by its item ID."""
        ...


class MacDriver:
    """Runs the fixed scripts above. Refuses off macOS, and reports any failure as a code that names no content."""

    def _run(self, script: str, *args: str) -> str:
        if sys.platform != "darwin":
            raise ActionNotPerformed("not_macos")
        try:
            done = subprocess.run(  # noqa: S603 - fixed script, arguments as argv  # nosec B603 B607
                ["osascript", "-e", script, *(["--"] if args and args[0].startswith("-") else []), *args],  # noqa: S607 - fixed executable name
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ActionNotPerformed("apple_unavailable") from None
        if done.returncode != 0:
            raise ActionNotPerformed("apple_permission_or_missing")
        return done.stdout.strip()

    def reminder_create(self, list_name: str, title: str, notes: str) -> str:
        """Run the helper command that creates a reminder and return the new item ID."""
        return self._run(REMINDER_CREATE, list_name, title, notes)

    def reminder_set_done(self, item_id: str, done: bool) -> bool:
        """Run the helper command that sets a reminder done state and return its previous state."""
        return self._run(REMINDER_DONE, item_id, "true" if done else "false") == "true"

    def reminder_delete(self, item_id: str) -> None:
        """Run the helper command that deletes a reminder."""
        self._run(REMINDER_DELETE, item_id)

    def note_create(self, folder: str, title: str, body: str) -> str:
        """Run the helper command that creates a note and return the new item ID."""
        return self._run(NOTE_CREATE, folder, title, body)

    def note_body(self, item_id: str) -> str:
        """Run the helper command that reads a note body."""
        return self._run(NOTE_BODY, item_id)

    def note_set_body(self, item_id: str, body: str) -> None:
        """Run the helper command that replaces a note body."""
        self._run(NOTE_SET_BODY, item_id, body)

    def note_delete(self, item_id: str) -> None:
        """Run the helper command that deletes a note."""
        self._run(NOTE_DELETE, item_id)


def _text(payload: dict[str, Any], key: str, limit: int, *, required: bool = True) -> str:
    value = payload.get(key, "")
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit or "\x00" in value:
        raise ActionNotPerformed("bad_argument")
    return value


def _reminder_steps(real: AppleDriver) -> tuple[Callable[..., Any], Callable[..., None], Callable[..., Any], Callable[..., None]]:
    """The reminder create and complete steps, each with its undo, over the driver."""

    def reminders_create(payload: dict[str, Any]) -> dict[str, Any]:
        if "due" in payload:  # the driver cannot store a due date yet: refused, never reported as done without one
            raise ActionNotPerformed("bad_argument")
        title = _text(payload, "title", MAX_TITLE_CHARS)
        list_name = _text(payload, "list", MAX_LIST_CHARS, required=False) or "Reminders"
        notes = _text(payload, "notes", MAX_BODY_CHARS, required=False)
        item_id = real.reminder_create(list_name, title, notes)
        return {"done": True, "id": item_id, "list": list_name}

    def reminders_undo(payload: dict[str, Any], result: dict[str, Any]) -> None:
        del payload
        real.reminder_delete(str(result["id"]))

    def reminders_complete(payload: dict[str, Any]) -> dict[str, Any]:
        item_id = _text(payload, "id", MAX_TITLE_CHARS)
        done = payload.get("done")
        if not isinstance(done, bool):
            raise ActionNotPerformed("bad_argument")
        prior = real.reminder_set_done(item_id, done)
        return {"done": True, "id": item_id, "prior_done": prior}

    def reminders_complete_undo(payload: dict[str, Any], result: dict[str, Any]) -> None:
        del payload
        real.reminder_set_done(str(result["id"]), bool(result["prior_done"]))

    return reminders_create, reminders_undo, reminders_complete, reminders_complete_undo


def _note_steps(real: AppleDriver) -> tuple[Callable[..., Any], Callable[..., None], Callable[..., Any], Callable[..., None]]:
    """The note create and append steps, each with its undo, over the driver."""

    def notes_create(payload: dict[str, Any]) -> dict[str, Any]:
        title = _text(payload, "title", MAX_TITLE_CHARS)
        body = _text(payload, "body", MAX_BODY_CHARS, required=False)
        folder = _text(payload, "folder", MAX_LIST_CHARS, required=False) or "Notes"
        item_id = real.note_create(folder, title, body)
        return {"done": True, "id": item_id, "folder": folder}

    def notes_undo(payload: dict[str, Any], result: dict[str, Any]) -> None:
        del payload
        real.note_delete(str(result["id"]))

    def notes_append(payload: dict[str, Any]) -> dict[str, Any]:
        item_id = _text(payload, "id", MAX_TITLE_CHARS)
        extra = _text(payload, "text", MAX_BODY_CHARS)
        prior = real.note_body(item_id)
        written = prior + "\n" + extra if prior else extra
        real.note_set_body(item_id, written)
        return {"done": True, "id": item_id, "prior_body": prior, "written_body": written}

    def notes_append_undo(payload: dict[str, Any], result: dict[str, Any]) -> None:
        del payload
        if real.note_body(str(result["id"])) != str(result["written_body"]):  # the owner edited the note since: restoring would erase that edit
            raise ActionNotPerformed("changed_since")
        real.note_set_body(str(result["id"]), str(result["prior_body"]))

    return notes_create, notes_undo, notes_append, notes_append_undo


def register_apple_actions(gateway: ActionGateway, driver: AppleDriver | None = None) -> None:
    """Register the four Apple actions. The Mac driver is used unless a driver is given (tests pass a fake)."""
    real: AppleDriver = driver or MacDriver()
    rem_create, rem_undo, rem_complete, rem_complete_undo = _reminder_steps(real)
    note_create, note_undo, note_append, note_append_undo = _note_steps(real)
    for name, run, undo in (
        ("apple_reminders.create", rem_create, rem_undo),
        ("apple_reminders.complete", rem_complete, rem_complete_undo),
        ("apple_notes.create", note_create, note_undo),
        ("apple_notes.append", note_append, note_append_undo),
    ):
        # outside_store: the effect is in Apple's own stores, not Atlas's, so the gateway keeps the durable uncertainty fence for it
        gateway.register(ActionSpec(name, frozenset({"local_reversible"}), run, undo=undo, outside_store=True))


__all__ = ["AppleDriver", "MacDriver", "register_apple_actions"]
