"""Free-window suggestions for an explicit owner-reviewed calendar interval."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .errors import CoreError

MAX_EVENTS = 5000
MAX_OPTIONS = 12
DURATIONS = (15, 30, 45, 60, 90, 120)
MAX_RANGE = timedelta(days=7)
MAX_AHEAD = timedelta(days=180)


@dataclass(frozen=True)
class Window:
    """A time window with a start and an end instant."""

    starts: datetime
    ends: datetime
    minutes: int
    apple: bool


def _instant(raw: object) -> datetime | None:
    if not isinstance(raw, str) or raw.endswith("-00:00"):  # a negative zero is an unknown offset
        return None
    try:
        stamp = datetime.fromisoformat(raw)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def selection(body: Mapping[str, Any], now: datetime) -> Window:
    """Read the requested calendar window from a request body, using the minutes and native calendar where given."""
    start, end, minutes = _instant(body.get("starts")), _instant(body.get("ends")), body.get("minutes")
    native = body.get("apple_calendar")
    if (
        start is None
        or end is None
        or type(minutes) is not int
        or minutes not in DURATIONS
        or type(native) is not bool
        or not now - timedelta(minutes=1) <= start < end <= now + MAX_AHEAD
        or end - start > MAX_RANGE
    ):
        raise CoreError("invalid_request")
    return Window(start, end, minutes, native)


def _busy(window: Window, records: Iterable[tuple[object, object]]) -> tuple[list[tuple[datetime, datetime]], bool]:
    intervals = []
    incomplete = False
    for count, (start_raw, end_raw) in enumerate(records, 1):
        if count > MAX_EVENTS:
            return [], True
        start, end = _instant(start_raw), _instant(end_raw)
        if start is None:
            incomplete = True
        elif start >= window.ends:
            continue
        elif end is None or end < start:
            incomplete = True  # do not guess the duration or call these suggestions safe
        elif end > max(start, window.starts):
            intervals.append((max(start, window.starts), min(end, window.ends)))
    return sorted(intervals), incomplete


def _gaps(window: Window, ordered: list[tuple[datetime, datetime]]) -> Iterable[tuple[datetime, datetime]]:
    cursor = window.starts
    for start, end in ordered:
        if cursor < start:
            yield cursor, start
        cursor = max(cursor, end)
    if cursor < window.ends:
        yield cursor, window.ends


def suggestions(window: Window, local: Iterable[tuple[object, object]], apple: list[tuple[str, str]] | None) -> dict[str, Any]:
    """Never equate incomplete Apple or local evidence with a free slot. No caller gets event titles."""
    basis = "atlas_and_apple" if window.apple else "atlas_only"
    blank: dict[str, Any] = {"state": "incomplete", "basis": basis, "windows": [], "more": False}
    if window.apple and apple is None:
        return blank
    intervals, incomplete = _busy(window, local)
    connected, apple_incomplete = _busy(window, apple or [])
    if incomplete or apple_incomplete:
        return blank
    options: list[dict[str, str]] = []
    duration = timedelta(minutes=window.minutes)
    for first, end in _gaps(window, sorted([*intervals, *connected])):
        start = first
        while start + duration <= end:
            if len(options) == MAX_OPTIONS:
                return {"state": "ready", "basis": basis, "windows": options, "more": True}
            stop = start + duration
            options.append({"starts": start.isoformat(), "ends": stop.isoformat()})
            start = stop
    return {"state": "ready", "basis": basis, "windows": options, "more": False}
