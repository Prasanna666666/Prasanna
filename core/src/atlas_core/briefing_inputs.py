"""Scoped local and explicitly connected inputs for a scheduled briefing."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .briefing import RECORD_ID, _item, _line, _moment
from .errors import CoreError
from .recordstore import RecordStore

_MAX_TRAVEL_REPORT = 50
_MIN_TEMP, _MAX_TEMP = -800, 700
_CONDITIONS = {
    "clear": "Clear",
    "cloudy": "Cloudy",
    "rain": "Rain",
    "snow": "Snow",
    "wind": "Wind",
    "fog": "Fog",
    "storm": "Storm",
}
_TRAVEL = {"delayed": "Delayed", "cancelled": "Cancelled", "changed": "Changed"}


def _view(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"state": "ready" if items else "empty", "reason": None, "items": items}


def unavailable(reason: str = "not_configured") -> dict[str, Any]:
    return {"state": "not_permitted" if reason == "not_permitted" else "unavailable", "reason": reason, "items": []}


def _utc(clock: datetime) -> str:
    return clock.astimezone(UTC).isoformat(timespec="microseconds")


class PriorityBriefingMail:
    def __init__(
        self,
        store: RecordStore,
        current_grant: Callable[[], str | None],
        find: Callable[[str], tuple[str, str, str] | None],
        clock: Callable[[], datetime],
    ) -> None:
        self._store, self._grant, self._find, self._clock = store, current_grant, find, clock

    def mark(self, source_id: str, include: bool, owner_active: Callable[[], bool] = lambda: True) -> dict[str, bool]:
        def check_owner() -> None:
            if not owner_active():
                raise CoreError("forbidden")

        check_owner()
        if not include:
            self._store.unmark_briefing_mail(source_id, before_commit=check_owner)
            return {"included": False}
        grant, now = self._grant(), self._clock()
        found = self._find(source_id) if grant else None
        if grant is None:
            raise CoreError("source_denied")
        if found is None or self._grant() != grant:
            raise CoreError("not_found")

        def check_mark() -> None:
            if self._grant() != grant:
                raise CoreError("source_denied")
            check_owner()

        if not self._store.change_briefing_mail_mark(
            source_id,
            grant,
            found[2],
            _utc(now + timedelta(days=7)),
            _utc(now),
            before_commit=check_mark,
        ):
            raise CoreError("conflict")
        return {"included": True}

    def collect(self) -> dict[str, Any]:
        grant, now = self._grant(), self._clock()
        if grant is None:
            return unavailable("not_permitted")
        items = []
        for source_id, expected in self._store.briefing_mail_marks(grant, _utc(now)):
            if self._grant() != grant:
                return unavailable("not_permitted")
            found = self._find(source_id)
            if found is None or found[2] != expected:
                continue
            subject, recorded_at, _ = found
            at = _moment(recorded_at)
            items.append(
                _item(f"priority:{source_id}:{expected}", "priority_message", source_id, title=_line(subject), at=at.isoformat() if at is not None else None)
            )
        return _view(items) if self._grant() == grant else unavailable("not_permitted")


def connected_weather(raw: object, now: datetime) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return unavailable("unconfirmed")
    area, degree, condition = raw.get("area"), raw.get("temperature_tenths_c"), raw.get("condition")
    when = _moment(raw.get("observed_at"))
    if not isinstance(area, str) or not area.strip() or not area.isprintable() or len(area) > 80:  # noqa: PLR2004 - source label bound
        return unavailable("unconfirmed")
    if type(degree) is not int or not _MIN_TEMP <= degree <= _MAX_TEMP or not isinstance(condition, str) or condition not in _CONDITIONS:
        return unavailable("unconfirmed")
    if when is None or not now - timedelta(hours=3) <= when <= now:
        return unavailable("unconfirmed")
    magnitude = abs(degree)
    temperature = f"{'-' if degree < 0 else ''}{magnitude // 10}.{magnitude % 10} °C"
    title = _line(f"{area}: {_CONDITIONS[condition]}, {temperature} (provider reading)")
    return _view([_item(f"weather:{_utc(when)}:{area}:{condition}:{degree}", "weather_report", "weather", title=title, at=when.isoformat())])


def connected_travel(raw: object, now: datetime) -> dict[str, Any]:
    updates = raw.get("updates") if isinstance(raw, dict) else None
    if not isinstance(updates, list) or len(updates) > _MAX_TRAVEL_REPORT:
        return unavailable("unconfirmed")
    found = []
    used = set()
    for value in updates:
        if not isinstance(value, dict):
            return unavailable("unconfirmed")
        key, name, state = value.get("id"), value.get("title"), value.get("status")
        recorded = _moment(value.get("observed_at"))
        if not isinstance(key, str) or not RECORD_ID.fullmatch(key) or key in used:
            return unavailable("unconfirmed")
        used.add(key)
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or recorded is None:
            return unavailable("unconfirmed")
        if isinstance(state, str) and state in _TRAVEL and now - timedelta(hours=24) <= recorded <= now:
            found.append(
                _item(f"travel-update:{key}:{_utc(recorded)}:{state}", "trip_update", key, title=_line(_TRAVEL[state] + ": " + name), at=recorded.isoformat())
            )
    return _view(found)
