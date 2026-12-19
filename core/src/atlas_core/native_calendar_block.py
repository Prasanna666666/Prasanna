"""One exact non-blocking local-calendar event. No invitations, sync calendars or script strings."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from .actions import ActionGateway, ActionNotPerformed, ActionSpec
from .errors import CoreError

_MAX_CALENDARS = 12
_MAX_OVERLAPPING_EVENTS = 5000
_MAX_TITLE = 100
_MAX_DURATION = timedelta(hours=12)
_ID = re.compile(r"[A-Za-z0-9._:/-]{1,200}")
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})")


@dataclass(frozen=True)
class CalendarTarget:
    identity: str
    label: str
    local_writable: bool


@dataclass(frozen=True)
class CalendarBlock:
    calendar: str
    title: str
    start: datetime
    end: datetime
    ordinary: bool = True
    revision: str | None = None

    def values(self) -> tuple[str, str, str, str, bool]:
        return self.calendar, self.title, self.start.astimezone(UTC).isoformat(), self.end.astimezone(UTC).isoformat(), self.ordinary

    def evidence(self) -> str:
        # Receipt carries only a fingerprint. The actual content is checked again for undo.
        return hashlib.sha256(json.dumps([self.values(), self.revision], ensure_ascii=True).encode("ascii")).hexdigest()


class LocalCalendarPort(Protocol):
    def targets(self) -> list[CalendarTarget]: ...
    def create(self, block: CalendarBlock, *, current: Callable[[], bool]) -> str: ...
    def read(self, identity: str) -> CalendarBlock | None: ...
    def remove(self, identity: str, expected: CalendarBlock, *, current: Callable[[], bool]) -> bool: ...


def _validate(payload: dict[str, Any]) -> CalendarBlock:
    if set(payload) != {"calendar", "title", "starts", "ends", "grant"}:
        raise CoreError("invalid_request")
    calendar, title, starts, ends, grant = (payload[key] for key in ("calendar", "title", "starts", "ends", "grant"))
    if (
        not isinstance(calendar, str)
        or not _ID.fullmatch(calendar)
        or not isinstance(grant, str)
        or not _ID.fullmatch(grant)
        or not isinstance(title, str)
        or not 1 <= len(title) <= _MAX_TITLE
        or title != title.strip()
        or not title.isprintable()
        or not isinstance(starts, str)
        or not _STAMP.fullmatch(starts)
        or not isinstance(ends, str)
        or not _STAMP.fullmatch(ends)
    ):
        raise CoreError("invalid_request")
    try:
        start, end = datetime.fromisoformat(starts), datetime.fromisoformat(ends)
        if not timedelta(0) < end - start <= _MAX_DURATION:
            raise ValueError
    except (ValueError, OverflowError):
        raise CoreError("invalid_request") from None
    return CalendarBlock(calendar, title, start.astimezone(UTC), end.astimezone(UTC))


class NativeCalendarBlocks:
    def __init__(self, port: LocalCalendarPort, current_grant: Callable[[], str | None]) -> None:
        self._port, self._current_grant = port, current_grant

    def targets(self, owner_active: Callable[[], bool]) -> dict[str, object]:
        grant = self._current_grant()
        if grant is None or not owner_active():
            raise CoreError("source_denied")
        targets = self._targets()
        if self._current_grant() != grant or not owner_active():
            raise CoreError("source_denied")
        return {"grant": grant, "calendars": [{"id": t.identity, "label": t.label} for t in targets]}

    def _targets(self) -> list[CalendarTarget]:
        try:
            rows = self._port.targets()
        except OSError:
            raise CoreError("source_denied") from None
        accepted = [row for row in rows if row.local_writable and _ID.fullmatch(row.identity) and 1 <= len(row.label) <= _MAX_TITLE and row.label.isprintable()]
        if len(accepted) > _MAX_CALENDARS or len({row.identity for row in accepted}) != len(accepted):
            raise CoreError("conflict")
        return accepted

    def install(self, gateway: ActionGateway) -> None:
        def apply(payload: dict[str, Any]) -> dict[str, Any]:
            return self._apply(payload, gateway.current_dispatch_authorized)

        def undo(payload: dict[str, Any], result: dict[str, Any]) -> None:
            self._undo(payload, result, gateway.current_dispatch_authorized)

        gateway.register(
            ActionSpec(
                "calendar.create_native_block",
                frozenset({"local_reversible"}),
                apply,
                undo,
                undo_available=lambda outcome: self._undo_candidate(outcome) is not None,
                outside_store=True,
            )
        )

    def _apply(self, payload: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        block = _validate(payload)

        def current() -> bool:
            return owner_active() and self._current_grant() == payload["grant"]

        if not current() or block.calendar not in {row.identity for row in self._targets()} or not current():
            raise CoreError("source_denied")
        identity = self._port.create(block, current=current)
        written = self._port.read(identity) if _ID.fullmatch(identity) and current() else None
        if written is None or written.values() != block.values() or written.revision is None or not current():
            raise OSError("native_calendar_result_unconfirmed")
        return {"id": identity, "exact": written.evidence(), "grant": payload["grant"]}

    def _undo_candidate(self, result: dict[str, Any]) -> CalendarBlock | None:
        if result.get("grant") is None or self._current_grant() != result["grant"]:
            return None
        identity = result.get("id")
        if not isinstance(identity, str) or not _ID.fullmatch(identity):
            return None
        try:
            current = self._port.read(identity)
        except OSError:
            return None
        return current if current is not None and current.ordinary and current.evidence() == result.get("exact") else None

    def _undo(self, payload: dict[str, Any], result: dict[str, Any], owner_active: Callable[[], bool]) -> None:
        grant = payload["grant"]
        current = lambda: owner_active() and self._current_grant() == grant  # noqa: E731
        block = self._undo_candidate(result) if current() else None
        if block is None or result.get("grant") != grant or not self._port.remove(result["id"], block, current=current):
            raise CoreError("conflict")


class EventKitLocalCalendar:
    """Narrow EventKit factory: a local-only calendar, one nonblocking event, verified reread and removal."""

    def __init__(self, framework: Any, permitted: Callable[[], bool], dates: Callable[[float], Any]) -> None:
        self._framework, self._permitted, self._dates = framework, permitted, dates

    def _store(self) -> Any:
        if not self._permitted():
            raise OSError("calendar_not_permitted")
        return self._framework.EKEventStore.alloc().init()

    def _local(self, calendar: Any) -> bool:
        return bool(
            calendar is not None
            and calendar.source() is not None
            and calendar.source().sourceType() == self._framework.EKSourceTypeLocal
            and calendar.allowsContentModifications()
            and calendar.supportedEventAvailabilities() & self._framework.EKCalendarEventAvailabilityFree
        )

    def targets(self) -> list[CalendarTarget]:
        store = self._store()
        choices = store.calendarsForEntityType_(self._framework.EKEntityTypeEvent)
        if choices is None:
            raise OSError("calendar_not_permitted")
        return [CalendarTarget(str(item.calendarIdentifier()), str(item.title()), True) for item in choices if self._local(item)]

    @staticmethod
    def _instant(value: Any) -> datetime:
        if value is None:
            raise OSError("calendar_read_incomplete")
        return datetime.fromtimestamp(float(value.timeIntervalSince1970()), UTC)

    def _shape(self, event: Any) -> CalendarBlock | None:
        if event is None or not self._local(event.calendar()):
            return None
        ordinary = (
            not (event.isAllDay() or event.hasRecurrenceRules() or event.attendees() or event.alarms() or event.location() or event.notes() or event.URL())
            and event.availability() == self._framework.EKEventAvailabilityFree
        )
        return CalendarBlock(
            str(event.calendar().calendarIdentifier()),
            str(event.title()),
            self._instant(event.startDate()),
            self._instant(event.endDate()),
            ordinary,
            self._instant(event.lastModifiedDate()).isoformat(),
        )

    def _checked_open_slot(self, store: Any, calendar: Any, block: CalendarBlock, current: Callable[[], bool]) -> tuple[Any, Any]:
        start, end = self._dates(block.start.timestamp()), self._dates(block.end.timestamp())
        try:
            descriptor = store.predicateForEventsWithStartDate_endDate_calendars_(start, end, [calendar])
            if descriptor is None:
                raise OSError("calendar_read_incomplete")
            items = store.eventsMatchingPredicate_(descriptor)
            if items is None or len(items) > _MAX_OVERLAPPING_EVENTS:
                raise OSError("calendar_read_incomplete")
            for item in items:
                if not current():
                    raise OSError("calendar_not_permitted")
                if str(item.title()) == block.title and self._instant(item.startDate()) == block.start and self._instant(item.endDate()) == block.end:
                    raise ActionNotPerformed("calendar_block_already_exists")
        except OSError:
            # Nothing has been saved yet. Do not treat this failure as an ambiguous post-commit result.
            raise ActionNotPerformed("calendar_preflight_unavailable") from None
        return start, end

    def create(self, block: CalendarBlock, *, current: Callable[[], bool]) -> str:
        store = self._store()
        calendar = store.calendarWithIdentifier_(block.calendar)
        if not current() or not self._local(calendar):
            raise OSError("calendar_not_permitted")
        start, end = self._checked_open_slot(store, calendar, block, current)
        event = self._framework.EKEvent.eventWithEventStore_(store)
        event.setCalendar_(calendar)
        event.setTitle_(block.title)
        event.setStartDate_(start)
        event.setEndDate_(end)
        event.setAvailability_(self._framework.EKEventAvailabilityFree)
        event.setAlarms_([])
        if not current() or not self._permitted() or not self._local(event.calendar()):
            raise OSError("calendar_not_permitted")
        done, _ = store.saveEvent_span_error_(event, self._framework.EKSpanThisEvent, None)
        identity = event.eventIdentifier()
        if not done or not identity:
            raise OSError("calendar_result_unconfirmed")
        return str(identity)

    def read(self, identity: str) -> CalendarBlock | None:
        return self._shape(self._store().eventWithIdentifier_(identity))

    def remove(self, identity: str, expected: CalendarBlock, *, current: Callable[[], bool]) -> bool:
        store = self._store()
        event = store.eventWithIdentifier_(identity)
        if self._shape(event) != expected or not current() or not self._permitted() or not self._local(event.calendar()):
            return False
        done, _ = store.removeEvent_span_error_(event, self._framework.EKSpanThisEvent, None)
        store.reset()
        return bool(done and store.eventWithIdentifier_(identity) is None)
