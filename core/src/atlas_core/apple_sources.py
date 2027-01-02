"""Apple Calendar, Reminders and Notes, read-only, written as files into a subfolder of the owner's documents folder (Apple/). The documents index
then reads them under the documents grant, with the same exact citations as any file. Each backend is replaced by a fake in tests; on a
machine that is not macOS, or without the owner's permission, a backend reports itself unavailable and nothing is written.

Calendar (with the birthdays macOS keeps in it): EventKit, events only, from a month back to a year ahead.
Reminders: EventKit through pyobjc (the optional `macos` extra), read with the owner's Reminders permission.
Notes: Notes' own AppleScript dictionary, read-only (the owner's Automation permission for Notes is required)."""

from __future__ import annotations

import hashlib
import html.parser
import json
import os
import re
import subprocess  # nosec B404 - every call uses a fixed argument list, no shell
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

SUBFOLDER = "Apple"  # written inside the documents folder; the scanner indexes it like any other folder
REMINDERS_FILE = "reminders.ics"
CALENDAR_FILE = "calendar.ics"
EVENTS_BACK, EVENTS_AHEAD = timedelta(days=31), timedelta(days=366)
NOTES_FOLDER = "notes"
_UNIT, _RECORD = "\x1f", "\x1e"
_NOTE_FIELDS = 4  # folder, title, body, id
ITEM_ID = re.compile(r"x-(?:apple-reminder|coredata)://[A-Za-z0-9/_.:-]{1,160}")  # the only id shapes written into an export
NOTE_ID_PREFIX = "Apple note id: "
_NO_DATE_YEAR = 0x7FFFFFFF  # EventKit marks an unset year with NSDateComponentUndefined  # AppleScript output separators: a title or body cannot contain them


class BackendUnavailable(Exception):
    """A source the machine or the owner cannot provide now. `reason` is a code, never content."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Reminder:
    """A reminder read from Apple Reminders: its title and optional due date."""

    title: str
    due: str | None  # YYYYMMDD, or None
    notes: str
    completed: bool
    list_name: str
    item_id: str = ""  # the id the Mac driver addresses (x-apple-reminder://...); written as the calendar UID so the site can mark it done


@dataclass(frozen=True)
class Note:
    """A note read from Apple Notes: its title and body text."""

    title: str
    body: str
    folder: str
    item_id: str = ""  # the id the Mac driver addresses (x-coredata://...); written as the note file's last line so the site can add to it


@dataclass(frozen=True)
class Event:
    """An event read from Apple Calendar. `starts` and `ends` are a day (whole-day event) or a moment with its zone."""

    title: str
    starts: date | datetime
    ends: date | datetime | None = None
    place: str = ""
    calendar: str = ""


class CalendarBackend(Protocol):
    """Reads the owner's events; it never adds, changes or removes one."""

    def events(self) -> list[Event]:
        """Return the events from EVENTS_BACK ago to EVENTS_AHEAD from now."""


class RemindersBackend(Protocol):
    """Source of reminders that can list them."""

    def reminders(self) -> list[Reminder]:
        """Return every reminder the backend can see."""
        ...


class NotesBackend(Protocol):
    """Source of notes that can list them."""

    def notes(self) -> list[Note]:
        """Return every note the backend can see."""
        ...


def _escape(value: str) -> str:
    """RFC 5545 text escaping for a calendar property."""
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def reminders_ics(items: list[Reminder]) -> bytes:
    """One VTODO per reminder: the summary, due date, notes, status and list. Written as a calendar file the document index reads per task."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Atlas//Apple Reminders export//EN"]
    for index, item in enumerate(items):
        uid = item.item_id if ITEM_ID.fullmatch(item.item_id) else f"atlas-reminder-{index}"
        lines += ["BEGIN:VTODO", f"UID:{uid}", f"SUMMARY:{_escape(item.title)}", f"CATEGORIES:{_escape(item.list_name)}"]
        if item.due:
            lines.append(f"DUE;VALUE=DATE:{item.due}")
        if item.notes:
            lines.append(f"DESCRIPTION:{_escape(item.notes)}")
        lines += [f"STATUS:{'COMPLETED' if item.completed else 'NEEDS-ACTION'}", "END:VTODO"]
    lines.append("END:VCALENDAR")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _stamp(name: str, moment: date | datetime) -> str:
    if isinstance(moment, datetime):
        return f"{name}:{moment.astimezone(UTC):%Y%m%dT%H%M%SZ}"
    return f"{name};VALUE=DATE:{moment:%Y%m%d}"


def calendar_ics(items: list[Event]) -> bytes:
    """One VEVENT per event: its title, start, end, place and calendar, in time order."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Atlas//Apple Calendar export//EN"]
    for index, item in enumerate(sorted(items, key=lambda event: (str(event.starts), event.title))):
        lines += ["BEGIN:VEVENT", f"UID:atlas-event-{index}", f"SUMMARY:{_escape(item.title)}", _stamp("DTSTART", item.starts)]
        lines += [_stamp("DTEND", item.ends)] if item.ends is not None else []
        lines += [f"LOCATION:{_escape(item.place)}"] if item.place else []
        lines += [f"CATEGORIES:{_escape(item.calendar)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda found: " " if found.group(1) in "nN" else found.group(1), value)


def _when(line: str) -> str | None:
    """A date or UTC time written by this module, as ISO text."""
    value = line.rpartition(":")[2]
    try:
        if len(value) == len("20261228"):
            return datetime.strptime(value, "%Y%m%d").date().isoformat()  # noqa: DTZ007 - a day, without a time
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()
    except ValueError:
        return None


def day_records(root: Path) -> list[tuple[str, str, dict[str, Any]]]:
    """What the last export holds for the day view, as (domain, title, fields): events with their start, and open reminders with their due date.
    Only the two files this module wrote are read; a missing or changed file gives nothing."""
    target = root / SUBFOLDER
    owned = _owned(target)
    found: list[tuple[str, str, dict[str, Any]]] = []
    for name, domain, stamp, field in ((CALENDAR_FILE, "calendar", "DTSTART", "starts"), (REMINDERS_FILE, "commitments", "DUE", "due_on")):
        path = target / name
        if name not in owned or path.is_symlink() or not _inside(path, target):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        for block in re.split(r"BEGIN:V(?:EVENT|TODO)", text)[1:]:
            lines = block.split("\n")
            title = next((_unescape(line[8:].strip()) for line in lines if line.startswith("SUMMARY:")), "")
            at = next((_when(line.strip()) for line in lines if line.startswith(stamp)), None)
            if title and at and "STATUS:COMPLETED" not in block:
                found.append((domain, title, {field: at}))
    return found


def note_text(note: Note) -> bytes:
    """A note as plain text: its folder and title, then its body. Blank lines separate paragraphs, so each paragraph is one citable block."""
    tail = f"\n{NOTE_ID_PREFIX}{note.item_id}\n" if ITEM_ID.fullmatch(note.item_id) else ""
    return f"{note.folder} / {note.title}\n\n{note.body.strip()}\n{tail}".encode()


class _Text(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        """Collect text found between HTML tags."""
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        """Add a line break for block-level HTML tags so the text keeps its paragraphs."""
        if tag in {"br", "p", "div", "li"}:
            self.parts.append("\n")


def plain(html_body: str) -> str:
    """A note's HTML body reduced to its text (tags and attributes dropped)."""
    parser = _Text()
    parser.feed(html_body)
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


class AppleScriptNotes:
    """Notes read through its AppleScript dictionary. Read-only: the script only reads name, body, container and id."""

    SCRIPT = (
        'tell application "Notes"\n'
        'set output to ""\n'
        "repeat with n in notes\n"
        "set output to output & (name of container of n) & (ASCII character 31) & (name of n) & (ASCII character 31) & (body of n)"
        " & (ASCII character 31) & (id of n) & (ASCII character 30)\n"
        "end repeat\n"
        "return output\n"
        "end tell"
    )

    def notes(self) -> list[Note]:
        """Read notes through the macOS helper, returning an empty list off macOS."""
        if sys.platform != "darwin":
            raise BackendUnavailable("not_macos")
        try:
            done = subprocess.run(["osascript", "-e", self.SCRIPT], capture_output=True, text=True, timeout=120, check=False)  # noqa: S603, S607 - fixed script, no input  # nosec B603 B607
        except (OSError, subprocess.TimeoutExpired):
            raise BackendUnavailable("notes_unreadable") from None
        if done.returncode != 0:
            raise BackendUnavailable("notes_permission_or_unavailable")
        out: list[Note] = []
        for record in filter(None, done.stdout.split(_RECORD)):
            fields = record.strip("\n").split(_UNIT)
            if len(fields) == _NOTE_FIELDS:
                out.append(Note(fields[1], plain(fields[2]), fields[0], fields[3].strip()))
        return out


class EventKitCalendar:
    """Events through EventKit (pyobjc). Read-only: it fetches events and never saves or removes one."""

    def events(self) -> list[Event]:
        """Read the events of every calendar the owner has, birthdays included."""
        if sys.platform != "darwin":
            raise BackendUnavailable("not_macos")
        try:
            import EventKit  # the optional macos extra; not installed on other systems
            from Foundation import NSDate
        except ImportError:
            raise BackendUnavailable("eventkit_not_installed") from None
        store = EventKit.EKEventStore.alloc().init()  # pragma: no cover - needs the macOS store
        if not _wait_for_access(store, EventKit.EKEntityTypeEvent):  # pragma: no cover
            raise BackendUnavailable("calendar_permission")
        now = datetime.now(UTC)  # pragma: no cover
        first, last = (NSDate.dateWithTimeIntervalSince1970_(moment.timestamp()) for moment in (now - EVENTS_BACK, now + EVENTS_AHEAD))  # pragma: no cover
        rows = store.eventsMatchingPredicate_(store.predicateForEventsWithStartDate_endDate_calendars_(first, last, None)) or []  # pragma: no cover
        return [_event(row) for row in rows]  # pragma: no cover


def _event(row: Any) -> Event:  # pragma: no cover - needs an EventKit event
    whole = bool(row.isAllDay())
    moments = [datetime.fromtimestamp(at.timeIntervalSince1970(), tz=UTC) if at is not None else None for at in (row.startDate(), row.endDate())]
    starts, ends = (at.astimezone().date() if whole and at is not None else at for at in moments)
    return Event(str(row.title() or ""), starts or datetime.now(UTC), None if whole else ends, str(row.location() or ""), str(row.calendar().title()))


class EventKitReminders:
    """Reminders through EventKit (pyobjc). Read-only: it fetches reminders and never saves or removes one."""

    def reminders(self) -> list[Reminder]:
        """Read reminders through the macOS helper, returning an empty list off macOS."""
        if sys.platform != "darwin":
            raise BackendUnavailable("not_macos")
        try:
            import EventKit  # the optional macos extra; not installed on other systems
        except ImportError:
            raise BackendUnavailable("eventkit_not_installed") from None
        store = EventKit.EKEventStore.alloc().init()
        granted = _wait_for_access(store, 1)  # EKEntityTypeReminder == 1
        if not granted:
            raise BackendUnavailable("reminders_permission")
        calendars = store.calendarsForEntityType_(EventKit.EKEntityTypeReminder) or []
        fetched = _fetch(store, calendars)
        out = []
        for item in fetched:
            item_id = "x-apple-reminder://" + str(item.calendarItemIdentifier())  # the id AppleScript's Reminders uses for the same item
            out.append(Reminder(str(item.title() or ""), _due(item), str(item.notes() or ""), bool(item.isCompleted()), str(item.calendar().title()), item_id))
        return out


def _wait_for_access(store: Any, kind: int) -> bool:  # pragma: no cover - needs the macOS permission prompt
    import threading

    done = threading.Event()
    result: list[bool] = []

    def handler(granted: bool, _error: object) -> None:
        result.append(bool(granted))
        done.set()

    full = {0: "requestFullAccessToEventsWithCompletion_", 1: "requestFullAccessToRemindersWithCompletion_"}[kind]  # macOS 14 and later
    if hasattr(store, full):
        getattr(store, full)(handler)
    else:
        store.requestAccessToEntityType_completion_(kind, handler)
    done.wait(120)
    return bool(result and result[0])


def _fetch(store: Any, calendars: list, timeout: float = 120) -> list:  # pragma: no cover - needs the macOS store
    import threading

    done = threading.Event()
    found: list = []

    def handler(items: list) -> None:
        found.extend(items or [])
        done.set()

    predicate = store.predicateForRemindersInCalendars_(calendars)
    store.fetchRemindersMatchingPredicate_completion_(predicate, handler)
    if not done.wait(timeout):  # a timeout is not an empty account: the caller keeps the previous export
        raise BackendUnavailable("reminders_timeout")
    return found


def _due(item: object) -> str | None:  # pragma: no cover - needs EventKit date components
    components = getattr(item, "dueDateComponents", lambda: None)()
    if components is None or components.year() == _NO_DATE_YEAR:
        return None
    return f"{components.year():04d}{components.month():02d}{components.day():02d}"


MANIFEST = ".atlas-manifest.json"  # the files Atlas itself wrote, relative to Apple/; only these may be replaced or removed


NOTE_FILE = re.compile(rf"{NOTES_FOLDER}/[0-9a-f]{{24}}\.txt")  # the exact shape _export_notes generates: notes/<24 hex>.txt


def _generated(rel: object) -> bool:
    """True only for the exact paths the exporter writes: reminders.ics, calendar.ics or notes/<generated-name>.txt."""
    return isinstance(rel, str) and (rel in (REMINDERS_FILE, CALENDAR_FILE) or NOTE_FILE.fullmatch(rel) is not None)


def _inside(path: Path, target: Path) -> bool:
    """True when path resolves to a location inside target, following no link."""
    return path.resolve().is_relative_to(target.resolve())


def _owned(target: Path) -> set[str]:
    """The relative paths Atlas wrote in an earlier export. A missing or unreadable manifest owns nothing, and an entry that is not
    exactly a generated path is ignored, so nothing outside the exporter's own files is ever replaced or removed."""
    try:
        files = json.loads((target / MANIFEST).read_text(encoding="utf-8")).get("files", [])
    except (OSError, ValueError, AttributeError):
        return set()
    if not isinstance(files, list):
        return set()
    return {rel for rel in files if _generated(rel)}


class _Revoked(Exception):
    """The owner's documents grant was withdrawn part-way through an export."""


def export(
    root: Path, reminders: RemindersBackend, notes: NotesBackend, permitted: Callable[[], bool] = lambda: True, calendar: CalendarBackend | None = None
) -> dict[str, object]:
    """Write what the backends can read into root/Apple. A backend that is unavailable leaves its files as they were and is reported by
    reason; a file that is written is written in full, through a temporary file, so the index never sees half of one. Files the owner
    created are never replaced or removed: only paths recorded in the Atlas manifest are touched. The grant is checked before every
    read, write and removal, so a withdrawal part-way through stops the export."""

    def gate() -> None:
        if not permitted():  # the Core's grant for the documents source
            raise _Revoked()

    report: dict[str, object] = {}
    try:
        gate()  # checked before any Apple data is read
        target = root / SUBFOLDER
        if target.is_symlink() or (target / NOTES_FOLDER).is_symlink():  # never write through a link the owner did not create
            return {"reminders": "unsafe_folder", "notes": "unsafe_folder"}
        target.mkdir(parents=True, exist_ok=True)
        owned = _owned(target)
        try:
            gate()
            items = reminders.reminders()
            if (target / REMINDERS_FILE).exists() and REMINDERS_FILE not in owned:
                report["reminders"] = "existing_file_not_owned"
            else:
                gate()
                _write(target / REMINDERS_FILE, reminders_ics(items))
                owned.add(REMINDERS_FILE)
                report["reminders"] = len(items)
        except BackendUnavailable as unavailable:
            report["reminders"] = unavailable.reason
        try:
            report["notes"] = _export_notes(target, notes, owned, gate)
        except BackendUnavailable as unavailable:
            report["notes"] = unavailable.reason
        if calendar is not None:
            report["calendar"] = _export_calendar(target, calendar, owned, gate)
        gate()
        _write(target / MANIFEST, json.dumps({"files": sorted(owned)}).encode("utf-8"))
    except _Revoked:
        return {**report, **{key: "not_permitted" for key in ("reminders", "notes", *(("calendar",) if calendar is not None else ())) if key not in report}}
    return report


def _export_calendar(target: Path, calendar: CalendarBackend, owned: set[str], gate: Callable[[], None]) -> object:
    gate()
    try:
        items = calendar.events()
    except BackendUnavailable as unavailable:
        return unavailable.reason
    if (target / CALENDAR_FILE).exists() and CALENDAR_FILE not in owned:
        return "existing_file_not_owned"
    gate()
    _write(target / CALENDAR_FILE, calendar_ics(items))
    owned.add(CALENDAR_FILE)
    return len(items)


def _export_notes(target: Path, notes: NotesBackend, owned: set[str], gate: Callable[[], None] = lambda: None) -> int:
    """Write the notes into target/notes and remove the Atlas-written notes the owner deleted. Raises BackendUnavailable on a refusal,
    leaving the previous export in place."""
    gate()
    notes_list = notes.notes()
    folder = target / NOTES_FOLDER
    folder.mkdir(exist_ok=True)
    wanted: dict[str, bytes] = {}
    for note in notes_list:
        name = hashlib.sha256(f"{note.folder}\x00{note.title}\x00{note.item_id}".encode()).hexdigest()[:24] + ".txt"
        if name in wanted:  # two notes with no distinct source id: keep the previous export rather than drop one silently
            raise BackendUnavailable("duplicate_note_identity")
        wanted[name] = note_text(note)
    if any((folder / name).exists() and f"{NOTES_FOLDER}/{name}" not in owned for name in wanted):
        raise BackendUnavailable("existing_file_not_owned")
    for name, data in wanted.items():
        gate()
        _write(folder / name, data)
        owned.add(f"{NOTES_FOLDER}/{name}")
    for rel in sorted(owned):  # a note the owner deleted is removed from the index too; only Atlas-written files are removed
        if NOTE_FILE.fullmatch(rel) is None or rel.split("/", 1)[1] in wanted:
            continue
        stale = target / rel
        if _inside(stale, target) and stale.is_file() and not stale.is_symlink():  # a link is never followed or unlinked
            gate()
            stale.unlink()
        owned.discard(rel)
    return len(notes_list)


def _write(path: Path, data: bytes) -> None:
    """Write through an exclusively created temporary file beside the target, then rename it over the target. A link at the temporary
    name cannot redirect the write, and a link at the target is replaced rather than followed."""
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".atlas-", suffix=".tmp")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(temp_name, path)
