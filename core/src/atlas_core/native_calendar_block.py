"""One exact non-blocking local-calendar event. No invitations, sync calendars or script strings."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from .actions import ActionGateway, ActionSpec
from .errors import CoreError

_MAX_CALENDARS = 12
_MAX_OVERLAPPING_EVENTS = 5000
_MAX_TITLE = 100
_MAX_DURATION = timedelta(hours=12)
_ID = re.compile(r"[A-Za-z0-9._:/-]{1,200}")
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})")


@dataclass(frozen=True)
class CalendarTarget:
    """A local calendar that a block can be written to, with its identity and label."""

    identity: str
    label: str
    local_writable: bool


@dataclass(frozen=True)
class CalendarBlock:
    """A calendar block to create: its calendar, title and start and end times."""

    calendar: str
    title: str
    start: datetime
    end: datetime
    ordinary: bool = True
    revision: str | None = None

    def values(self) -> tuple[str, str, str, str, bool]:
        """Return the block's calendar, title, UTC start and end times and its flag as a tuple."""
        return self.calendar, self.title, self.start.astimezone(UTC).isoformat(), self.end.astimezone(UTC).isoformat(), self.ordinary

    def evidence(self) -> str:
        # Receipt carries only a fingerprint. The actual content is checked again for undo.
        """Return a SHA-256 digest of the block's values and revision, as evidence."""
        return hashlib.sha256(json.dumps([self.values(), self.revision], ensure_ascii=True).encode("ascii")).hexdigest()


class LocalCalendarPort(Protocol):
    """The interface a local calendar adapter provides to list, create, read and remove blocks."""

    def targets(self) -> list[CalendarTarget]:
        """List the calendars that blocks can be written to."""

    def create(self, block: CalendarBlock, *, current: Callable[[], bool]) -> str:
        """Create a block in the calendar if the current check still allows it, and return its identity."""

    def read(self, identity: str) -> CalendarBlock | None:
        """Return the block with this identity, or None if it does not exist."""

    def remove(self, identity: str, expected: CalendarBlock, *, current: Callable[[], bool]) -> bool:
        """Remove the block if it still matches the expected block and the current check allows it."""


def _identifiers_ok(calendar: Any, grant: Any) -> bool:
    return isinstance(calendar, str) and bool(_ID.fullmatch(calendar)) and isinstance(grant, str) and bool(_ID.fullmatch(grant))


def _text_ok(title: Any, starts: Any, ends: Any) -> bool:
    return (
        isinstance(title, str)
        and 1 <= len(title) <= _MAX_TITLE
        and title == title.strip()
        and title.isprintable()
        and isinstance(starts, str)
        and bool(_STAMP.fullmatch(starts))
        and isinstance(ends, str)
        and bool(_STAMP.fullmatch(ends))
    )


def _validate(payload: dict[str, Any]) -> CalendarBlock:
    if set(payload) != {"calendar", "title", "starts", "ends", "grant"}:
        raise CoreError("invalid_request")
    calendar, title, starts, ends, grant = (payload[key] for key in ("calendar", "title", "starts", "ends", "grant"))
    if not (_identifiers_ok(calendar, grant) and _text_ok(title, starts, ends)):
        raise CoreError("invalid_request")
    try:
        start, end = datetime.fromisoformat(starts), datetime.fromisoformat(ends)
        if not timedelta(0) < end - start <= _MAX_DURATION:
            raise ValueError
    except (ValueError, OverflowError):
        raise CoreError("invalid_request") from None
    return CalendarBlock(calendar, title, start.astimezone(UTC), end.astimezone(UTC))


class NativeCalendarBlocks:
    """Calendar block handling: lists targets and creates or removes blocks under the owner's grant."""

    def __init__(self, port: LocalCalendarPort, current_grant: Callable[[], str | None]) -> None:
        self._port, self._current_grant = port, current_grant

    def targets(self, owner_active: Callable[[], bool]) -> dict[str, object]:
        """List calendar targets for the owner, refusing if there is no grant or the owner is not active."""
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
        """Register the calendar block action with the action gateway."""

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
