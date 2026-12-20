"""The owner's own Calendar, Contacts, Notes and Photos on macOS, as read-only sources behind the same seam as Mail (Stage 5; G-021 does not apply: these are ordinary sources).

Everything the Core knows about the operating system is behind `Platform`: its permission status for a domain, a request for that permission, and a bounded read of the data as `Record`s. `ObjcPlatform`
is the real one (EventKit, Contacts and Photos through pyobjc; Notes through the system's own scripting interface); tests and Linux use a fake. A source reads nothing unless the platform says the permission is
granted, a denied or undecided permission is reported as such and never guessed, and what is read is metadata and text the owner wrote: Photos gives dates, kind and size, never pixels or locations.

The permission prompt is asked for ONLY when the owner turns the source on (`request`), never while the Core merely checks status.
"""

from __future__ import annotations

import hashlib
import json
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
from calendar import monthrange
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import islice
from typing import Any, Protocol

from .access import GRANTED, MISSING, UNKNOWN, PermissionEvidence
from .mail import InMemoryMailbox, ListPage, MailError
from .native_calendar_block import EventKitLocalCalendar, LocalCalendarPort
from .records import Record, RecordError, as_message

DOMAINS = ("calendar", "contacts", "notes", "photos")
MAX_RECORDS = 5000
MAX_NOTE_TEXT = 20_000
MAX_NOTE_TITLE = 200
CONTACT_FIELD_LIMITS = {"name": 200, "organisation": 200, "role": 200, "email": 400, "phone": 200}
MAX_NATIVE_ID = 1024
EVENT_WINDOW = (timedelta(days=90), timedelta(days=365))  # how far back and forward calendar events are read
OSASCRIPT_TIMEOUT = 60
NOTES_PROBE_TIMEOUT = 20
PHOTOS_IMAGE = 1  # PHAssetMediaTypeImage
PHOTOS_VIDEO = 2  # PHAssetMediaTypeVideo
PHOTOS_ACCESS_LIMITED = 4


class Platform(Protocol):
    def status(self, domain: str) -> str:
        """granted | missing | unknown, from the operating system, asking nothing of the owner."""
        ...

    def request(self, domain: str) -> None:
        """Ask the operating system for the permission (shows its prompt once, when it has not been decided)."""
        ...

    def fetch(self, domain: str, now: datetime) -> list[Record]:
        """The domain's records, bounded. Raises PermissionError if the permission is not granted."""
        ...


@dataclass(frozen=True)
class NativeSnapshot:
    records: list[Record]
    limited: bool = False


def _bounded_records(values: Iterable[tuple[Record | None, bool]], *, limited: bool) -> NativeSnapshot:
    records: dict[str, Record] = {}
    disputed: set[str] = set()
    for entry, clipped in values:
        limited = limited or clipped or entry is None
        if entry is None:
            continue
        if entry.record_id in records:
            limited = True
            if records[entry.record_id] != entry:
                disputed.add(entry.record_id)
        else:
            records[entry.record_id] = entry
    return NativeSnapshot([entry for identity, entry in records.items() if identity not in disputed], limited)


class MacPermissions:
    """The platform-permission provider for these four domains; anything else goes to `inner`."""

    def __init__(self, platform: Platform, inner: Any, clock: Callable[[], datetime] | None = None) -> None:
        self._platform, self._inner = platform, inner
        self._clock = clock or (lambda: datetime.now(UTC))

    def current(self, source_type: str) -> PermissionEvidence:
        if source_type not in DOMAINS:
            return self._inner.current(source_type)
        try:
            state = self._platform.status(source_type)
        except Exception:  # noqa: BLE001  (no answer is no evidence)
            state = UNKNOWN
        return PermissionEvidence(source_type, state if state in (GRANTED, MISSING) else UNKNOWN, self._clock())


class NativeRecords(InMemoryMailbox):
    """One domain's records from the platform, behind the Mail seam (`list_page`, `read`). The data is read at the first page of a scan, so an index run sees one consistent snapshot; a denied permission
    gives an empty source, never a partial or guessed one."""

    def __init__(self, platform: Platform, domain: str, clock: Callable[[], datetime] | None = None) -> None:
        super().__init__([], order="newest_first")
        self._platform, self.domain = platform, domain
        self._clock = clock or (lambda: datetime.now(UTC))
        self._coverage_limited = False
        self._window: tuple[str, str] | None = None

    def local_calendar_port(self) -> LocalCalendarPort | None:
        factory = getattr(self._platform, "local_calendar_port", None)
        return factory() if self.domain == "calendar" and callable(factory) else None

    def metadata_snapshot(self) -> list[Record]:
        """Bounded live snapshot of this adapter's records, behind its normal OS permission check."""
        # one record past the cap, so the caller can tell the cap was reached (PRD-Q09); the caller applies and reports the cap
        return self._platform.fetch(self.domain, self._clock())[: MAX_RECORDS + 1]

    def photo_metadata_snapshot(self, filters: dict[str, str]) -> list[Record]:
        """Ask the OS to narrow its metadata before applying the recent-item bound."""
        port = getattr(self._platform, "photo_metadata", None)
        if self.domain != "photos" or not callable(port):
            return self.metadata_snapshot()
        # one record past the cap, so the caller can tell the cap was reached (PRD-Q09)
        return port(self._clock(), {key: value for key, value in filters.items() if key in {"month", "kind", "favourite", "at"}})[: MAX_RECORDS + 1]

    def busy_snapshot(self, starts: datetime, ends: datetime) -> list[tuple[str, str]] | None:
        port = getattr(self._platform, "busy_intervals", None)
        if self.domain != "calendar" or not callable(port):
            return None
        return port(starts, ends)

    def _refresh(self) -> None:
        now = self._clock()
        if self.domain == "calendar":
            now = now.astimezone(UTC).replace(microsecond=0)
        window: tuple[str, str] | None = None
        try:
            loader = getattr(self._platform, "fetch_snapshot", None)
            snapshot = loader(self.domain, now) if callable(loader) else NativeSnapshot(self._platform.fetch(self.domain, now)[:MAX_RECORDS])
            if self.domain == "calendar":
                start, end = now - EVENT_WINDOW[0], now + EVENT_WINDOW[1]
                window = (start.isoformat().replace("+00:00", "Z"), end.isoformat().replace("+00:00", "Z"))
        except PermissionError:  # denied: an empty source (the access layer withdraws the grant and purges what was derived)
            snapshot = NativeSnapshot([])
        except OSError:  # the system did not answer: NOT an empty source. The scan stops before anything is written, the index keeps what it has, and coverage says the scan did not finish
            raise MailError("source_unavailable") from None
        # A capped listing is not the whole source. Calendar intentionally reads
        # only a rolling window, even when it contains fewer than the work bound.
        bounded = snapshot.limited or len(snapshot.records) >= MAX_RECORDS or self.domain == "calendar"
        snapshot = _bounded_records(((record, False) for record in islice(snapshot.records, MAX_RECORDS)), limited=bounded)
        self._coverage_limited = snapshot.limited
        self._window = window
        self.messages = {record.record_id: as_message(record) for record in snapshot.records}

    def list_page(self, cursor: str | None, limit: int) -> ListPage:
        if cursor is None:
            self._refresh()
        page = super().list_page(cursor, limit)
        return ListPage(page.items, page.next_cursor, self._coverage_limited, self._window)


# -- the real platform -----------------------------------------------------------------------------------------------------------------------------
_AUTH = {  # EventKit, Contacts and Photos authorization statuses, as the system defines them
    "full": (3, 4),  # authorized / full access; Photos also 4 = limited (the library the owner chose)
    "undecided": (0,),
}


def photo_record_id(native_identifier: str) -> str:
    """Keep the original Photos identifier local to PhotoKit, without lossy sanitisation."""
    return "pho-" + hashlib.sha256(native_identifier.encode("utf-8")).hexdigest()


def _iso(value: Any) -> str:
    """An NSDate as an ISO 8601 UTC instant."""
    return datetime.fromtimestamp(float(value.timeIntervalSince1970()), UTC).isoformat()


def _clean(text: Any, limit: int = 4000) -> str:
    return " ".join(str(text or "").split())[:limit]


def _event_record(event: Any) -> Record | None:
    raw = event.eventIdentifier()
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_NATIVE_ID:
        return None
    try:
        starts, ends = _iso(event.startDate()), _iso(event.endDate())
        if datetime.fromisoformat(ends) < datetime.fromisoformat(starts):
            return None
        # The same EventKit identifier can occur on different dates, and punctuation
        # is significant. Hash the raw identifier with the exact occurrence start.
        key = json.dumps([raw, starts], ensure_ascii=True, separators=(",", ":")).encode("ascii")
        ident = "cal-" + hashlib.sha256(key).hexdigest()[:32]
        fields = {"starts": starts, "ends": ends}
        if place := event.location():
            fields["location"] = _clean(place, 300)
        names = [_clean(name, 80) for person in (event.attendees() or []) if (name := person.name())]
        if names:
            fields["attendees"] = ", ".join(names)[:500]
        if note := event.notes():
            fields["note"] = _clean(note)
        return Record(ident, "calendar", starts, _clean(event.title(), 200) or "Event", fields)
    except (RecordError, AttributeError, OSError, TypeError, ValueError, OverflowError):
        return None


def _private_native_identity(prefix: str, raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_NATIVE_ID:
        return None
    wire = json.dumps(raw, ensure_ascii=True).encode("ascii")
    return prefix + hashlib.sha256(wire).hexdigest()[:32]


def _native_modification(value: object) -> str:
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.utcoffset() is not None:
                return stamp.astimezone(UTC).isoformat()
        except (ValueError, OverflowError):
            pass
    return ""  # unknown; a scan date is not a modification date


def _note_record(row: dict[str, Any]) -> tuple[Record | None, bool]:
    raw, text = row.get("id"), row.get("text")
    ident = _private_native_identity("note-", raw)
    if ident is None or not isinstance(text, str) or not text.strip():
        return None, False
    name = str(row.get("name") or "")
    fields = {"text": _clean(text, MAX_NOTE_TEXT)}
    clipped = len(text) > MAX_NOTE_TEXT or len(name) > MAX_NOTE_TITLE
    return Record(ident, "notes", _native_modification(row.get("modified")), _clean(name, MAX_NOTE_TITLE) or "Note", fields), clipped


def _contact_record(contact: Any) -> tuple[Record | None, bool]:
    values = {
        "name": f"{contact.givenName() or ''} {contact.familyName() or ''}",
        "organisation": str(contact.organizationName() or ""),
        "role": str(contact.jobTitle() or ""),
        "email": ", ".join(str(entry.value() or "") for entry in (contact.emailAddresses() or [])),
        "phone": ", ".join(str(entry.value().stringValue() or "") for entry in (contact.phoneNumbers() or [])),
    }
    compact = {key: " ".join(value.split()) for key, value in values.items()}
    fields = {key: value[: CONTACT_FIELD_LIMITS[key]] for key, value in compact.items() if value}
    ident = _private_native_identity("con-", contact.identifier())
    if "name" not in fields or ident is None:
        return None, False
    clipped = any(len(value) > CONTACT_FIELD_LIMITS[key] for key, value in compact.items())
    return Record(ident, "contacts", "", fields["name"], fields), clipped


def _photo_filter(now: datetime, filters: dict[str, str]) -> tuple[str, list[datetime | int]]:
    """Constants form the PhotoKit predicate; user input supplies only validated literal arguments."""
    clauses = ["creationDate <= %@"]
    values: list[datetime | int] = [now]
    if month := filters.get("month"):
        starts = datetime.fromisoformat(month + "-01").replace(tzinfo=UTC)
        ends = starts + timedelta(days=monthrange(starts.year, starts.month)[1])
        clauses.extend(("creationDate >= %@", "creationDate < %@"))
        values.extend((starts, ends))
    if stamp := filters.get("at"):
        second = datetime.fromisoformat(stamp)
        clauses.extend(("creationDate >= %@", "creationDate < %@"))
        values.extend((second, second + timedelta(seconds=1)))
    media = {"photo": PHOTOS_IMAGE, "video": PHOTOS_VIDEO}
    if (code := media.get(filters.get("kind", ""))) is not None:
        clauses.append("mediaType == %@")
        values.append(code)
    else:
        clauses.append("(mediaType == %@ OR mediaType == %@)")
        values.extend((PHOTOS_IMAGE, PHOTOS_VIDEO))
    if filters.get("favourite") == "true":
        clauses.append("favorite == YES")
    return " AND ".join(clauses), values


def _photo_index_filter() -> tuple[str, list[datetime | int]]:
    # The all-source index isn't a dated timeline view. Keep future or
    # undated entries visible to coverage checks instead of silently filtering them out here.
    return "mediaType == %@ OR mediaType == %@", [PHOTOS_IMAGE, PHOTOS_VIDEO]


class ObjcPlatform:
    """The real platform. Importing its frameworks fails off macOS, so it is constructed only there; every read goes through the system's own permission, which this process cannot widen."""

    def __init__(self, runner: Callable[..., Any] = subprocess.run) -> None:
        import Contacts
        import EventKit
        import Photos
        from Foundation import NSSortDescriptor

        self._sort_descriptor = NSSortDescriptor

        self._ek, self._cn, self._ph, self._run = EventKit, Contacts, Photos, runner
        self._notes_probe: tuple[datetime, str] | None = None

    # permission ------------------------------------------------------------------------------------------------------------------------------------
    def _map(self, code: int, undecided: int = 0) -> str:
        if code in _AUTH["full"]:
            return GRANTED
        return UNKNOWN if code == undecided else MISSING

    def status(self, domain: str) -> str:
        if domain == "calendar":
            return self._map(int(self._ek.EKEventStore.authorizationStatusForEntityType_(self._ek.EKEntityTypeEvent)))
        if domain == "contacts":
            return self._map(int(self._cn.CNContactStore.authorizationStatusForEntityType_(self._cn.CNEntityTypeContacts)))
        if domain == "photos":
            return self._map(int(self._ph.PHPhotoLibrary.authorizationStatusForAccessLevel_(self._ph.PHAccessLevelReadWrite)))
        if domain == "notes":
            return self._notes_status()
        return UNKNOWN

    def request(self, domain: str) -> None:
        def ignore(*_args: Any) -> None:
            return None

        if domain == "calendar":
            self._ek.EKEventStore.alloc().init().requestFullAccessToEventsWithCompletion_(ignore)
        elif domain == "contacts":
            self._cn.CNContactStore.alloc().init().requestAccessForEntityType_completionHandler_(self._cn.CNEntityTypeContacts, ignore)
        elif domain == "photos":
            self._ph.PHPhotoLibrary.requestAuthorizationForAccessLevel_handler_(self._ph.PHAccessLevelReadWrite, ignore)
        elif domain == "notes":
            self._script("Application('Notes').name()")  # the first scripted call shows the system's Automation prompt

    # notes (no framework exists: the system's scripting interface, under the Automation permission) -----------------------------------------------
    def _script(self, source: str, timeout: float = OSASCRIPT_TIMEOUT) -> str:
        try:
            done = self._run(["osascript", "-l", "JavaScript", "-e", source], capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise OSError("notes_timeout") from None  # Notes did not answer in time (it may be starting, or waiting on a prompt): no data, never a hang
        if done.returncode != 0:
            raise PermissionError("notes_not_permitted") if "-1743" in (done.stderr or "") else OSError("notes_failed")
        return str(done.stdout)

    def _notes_status(self) -> str:
        now = datetime.now(UTC)
        if self._notes_probe is not None and now - self._notes_probe[0] < timedelta(minutes=5):
            return self._notes_probe[1]  # a probe can launch the Notes app: asked at most every few minutes
        try:
            self._script("Application('Notes').name()", NOTES_PROBE_TIMEOUT)
            state = GRANTED
        except PermissionError:
            state = MISSING
        except OSError:
            state = UNKNOWN
        self._notes_probe = (now, state)
        return state

    # reading ---------------------------------------------------------------------------------------------------------------------------------------
    def fetch(self, domain: str, now: datetime) -> list[Record]:
        return self.fetch_snapshot(domain, now).records

    def fetch_snapshot(self, domain: str, now: datetime) -> NativeSnapshot:
        if domain == "photos":
            return self._photo_snapshot(now, None)
        if self.status(domain) != GRANTED:
            raise PermissionError(domain)
        if domain == "notes":
            return self._notes()
        if domain == "contacts":
            return self._contacts()
        if domain == "calendar":
            return NativeSnapshot(self._events(now), True)
        raise KeyError(domain)

    def busy_intervals(self, starts: datetime, ends: datetime) -> list[tuple[str, str]] | None:
        """Read only start/end times. A capped or failed platform read cannot establish a free window."""
        from Foundation import NSDate

        if self.status("calendar") != GRANTED:
            raise PermissionError("calendar")
        store = self._ek.EKEventStore.alloc().init()
        predicate = store.predicateForEventsWithStartDate_endDate_calendars_(
            NSDate.dateWithTimeIntervalSince1970_(starts.timestamp()), NSDate.dateWithTimeIntervalSince1970_(ends.timestamp()), None
        )
        events = store.eventsMatchingPredicate_(predicate)
        if events is None or len(events) >= MAX_RECORDS:
            return None
        return [(_iso(event.startDate()), _iso(event.endDate())) for event in events]

    def local_calendar_port(self) -> LocalCalendarPort:
        from Foundation import NSDate

        return EventKitLocalCalendar(self._ek, lambda: self.status("calendar") == GRANTED, NSDate.dateWithTimeIntervalSince1970_)

    def _events(self, now: datetime) -> list[Record]:
        from Foundation import NSDate

        store = self._ek.EKEventStore.alloc().init()
        start, end = (now - EVENT_WINDOW[0]).timestamp(), (now + EVENT_WINDOW[1]).timestamp()
        predicate = store.predicateForEventsWithStartDate_endDate_calendars_(
            NSDate.dateWithTimeIntervalSince1970_(start), NSDate.dateWithTimeIntervalSince1970_(end), None
        )
        events = store.eventsMatchingPredicate_(predicate)
        if events is None:
            raise OSError("calendar_unavailable")
        return _bounded_records(((_event_record(event), False) for event in islice(events, MAX_RECORDS)), limited=True).records

    def _contacts(self) -> NativeSnapshot:
        cn = self._cn
        keys = [
            cn.CNContactGivenNameKey,
            cn.CNContactFamilyNameKey,
            cn.CNContactOrganizationNameKey,
            cn.CNContactJobTitleKey,
            cn.CNContactEmailAddressesKey,
            cn.CNContactPhoneNumbersKey,
        ]
        request = cn.CNContactFetchRequest.alloc().initWithKeysToFetch_(keys)
        collected: list[Any] = []

        def remember(contact: Any, _stop: Any) -> None:
            if len(collected) <= MAX_RECORDS:
                collected.append(contact)

        response = cn.CNContactStore.alloc().init().enumerateContactsWithFetchRequest_error_usingBlock_(request, None, remember)
        ok = response[0] if isinstance(response, tuple) and response else response
        if not ok:
            raise OSError("contacts_unavailable")
        return _bounded_records((_contact_record(contact) for contact in islice(collected, MAX_RECORDS)), limited=len(collected) > MAX_RECORDS)

    def _notes(self) -> NativeSnapshot:
        script = (
            "JSON.stringify(Application('Notes').notes().slice(0,"
            + str(MAX_RECORDS + 1)
            + ").map(n=>({id:n.id(),name:n.name(),text:Array.from(n.plaintext()).slice(0,"
            + str(MAX_NOTE_TEXT + 1)
            + ").join(''),modified:n.modificationDate().toISOString()})))"
        )
        try:
            rows = json.loads(self._script(script))
        except ValueError:
            raise OSError("notes_unreadable") from None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise OSError("notes_unreadable")
        return _bounded_records((_note_record(row) for row in islice(rows, MAX_RECORDS)), limited=len(rows) > MAX_RECORDS)

    def photo_metadata(self, now: datetime, filters: dict[str, str]) -> list[Record]:
        return self._photo_snapshot(now, filters).records

    def _photo_snapshot(self, now: datetime, filters: dict[str, str] | None) -> NativeSnapshot:
        from Foundation import NSDate, NSPredicate

        if self.status("photos") != GRANTED:
            raise PermissionError("photos")
        status = self._ph.PHPhotoLibrary.authorizationStatusForAccessLevel_(self._ph.PHAccessLevelReadWrite)
        if self._map(int(status)) != GRANTED:
            raise PermissionError("photos")
        expression, values = _photo_index_filter() if filters is None else _photo_filter(now, filters)
        arguments = [NSDate.dateWithTimeIntervalSince1970_(value.timestamp()) if isinstance(value, datetime) else value for value in values]
        predicate = NSPredicate.predicateWithFormat_argumentArray_(expression, arguments)
        return self._photos(predicate, limited=int(status) == PHOTOS_ACCESS_LIMITED)

    def _photos(self, predicate: Any, *, limited: bool) -> NativeSnapshot:
        ph = self._ph
        options = ph.PHFetchOptions.alloc().init()
        options.setFetchLimit_(MAX_RECORDS)
        options.setPredicate_(predicate)
        options.setSortDescriptors_([self._sort_descriptor.sortDescriptorWithKey_ascending_("creationDate", False)])
        assets = ph.PHAsset.fetchAssetsWithOptions_(options)
        out = []
        count = int(assets.count())
        limited = limited or count >= MAX_RECORDS
        for index in range(min(count, MAX_RECORDS)):
            asset = assets.objectAtIndex_(index)
            created, identifier = asset.creationDate(), asset.localIdentifier()
            media_type = int(asset.mediaType())
            if created is None or not identifier or media_type not in (PHOTOS_IMAGE, PHOTOS_VIDEO):
                limited = True
                continue
            taken = _iso(created)
            kind = "video" if media_type == PHOTOS_VIDEO else "photo"
            fields = {"kind": kind, "taken": taken, "size": f"{int(asset.pixelWidth())}x{int(asset.pixelHeight())}"}
            if asset.isFavorite():
                fields["favourite"] = "yes"
            out.append(Record(photo_record_id(str(identifier)), "photos", taken, f"{kind.capitalize()} {taken[:10]}", fields))
        return NativeSnapshot(out, limited)
