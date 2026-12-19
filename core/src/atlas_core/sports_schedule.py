"""Read-only dated fixture schedules, not a live feed or ticket inventory."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_BYTES = 64 * 1024
MAX_ROWS = 300
_LABEL_CAP = 180
_LINK_CAP = 600
_ZONE_CAP = 64
_PUBLIC_HOST = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}\Z")
SPORTS = ("cricket", "badminton", "field_hockey", "olympics", "athletics", "classical_chess", "other")
_STATUS = frozenset({"scheduled", "postponed", "cancelled", "completed"})
_IDENTIFIER = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")
_RFC3339 = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})\Z")
_FIELDS = {"id", "sport", "title", "competition", "status", "starts", "zone", "venue", "source"}


class ScheduleError(ValueError):
    """A closed refusal code; no input echo."""


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ScheduleError("duplicate_schedule_field")
        result[key] = value
    return result


def _instant(value: Any) -> datetime:
    if not isinstance(value, str) or not _RFC3339.fullmatch(value) or value.endswith("-00:00"):
        raise ScheduleError("invalid_schedule_time")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ScheduleError("invalid_schedule_time") from None
    return parsed


def _label(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= _LABEL_CAP or value != value.strip() or not value.isprintable():
        raise ScheduleError("invalid_schedule_label")
    return value


def _link(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= _LINK_CAP or not value.isascii() or "\\" in value or any(c.isspace() for c in value):
        raise ScheduleError("invalid_schedule_source")
    try:
        parts = urlsplit(value)
        if (
            parts.scheme == "https"
            and parts.hostname
            and _PUBLIC_HOST.fullmatch(parts.hostname)
            and not parts.hostname.endswith((".local", ".localhost", ".internal"))
            and parts.netloc == parts.hostname
            and not parts.query
            and not parts.fragment
        ):
            return value
    except ValueError:
        pass
    raise ScheduleError("invalid_schedule_source")


def _fixture(raw: Any) -> tuple[dict[str, Any], datetime | None]:
    if not isinstance(raw, dict) or set(raw) != _FIELDS:
        raise ScheduleError("invalid_fixture")
    identifier, sport, status = raw["id"], raw["sport"], raw["status"]
    if not isinstance(identifier, str) or not _IDENTIFIER.fullmatch(identifier) or not isinstance(sport, str) or sport not in SPORTS:
        raise ScheduleError("invalid_fixture")
    if not isinstance(status, str) or status not in _STATUS:
        raise ScheduleError("invalid_fixture")
    stamp = None if raw["starts"] is None else _instant(raw["starts"])
    zone = raw["zone"]
    if stamp is None and (status in ("scheduled", "completed") or zone is not None):
        raise ScheduleError("invalid_schedule_time")
    if stamp is not None:
        _zone(stamp, zone)
    return {
        "id": identifier,
        "sport": sport,
        "status": status,
        "starts": raw["starts"],
        "zone": zone,
        "title": _label(raw["title"]),
        "competition": _label(raw["competition"]),
        "venue": None if raw["venue"] is None else _label(raw["venue"]),
        "source": _link(raw["source"]),
    }, stamp


def _zone(stamp: datetime, identifier: Any) -> None:
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= _ZONE_CAP or identifier.startswith("/") or ".." in identifier.split("/"):
        raise ScheduleError("invalid_schedule_zone")
    try:
        zone = ZoneInfo(identifier)
    except (ZoneInfoNotFoundError, ValueError):
        raise ScheduleError("invalid_schedule_zone") from None
    if stamp.astimezone(zone).utcoffset() != stamp.utcoffset():
        raise ScheduleError("invalid_schedule_time")


def preview(raw: bytes, now: datetime) -> dict[str, Any]:
    if not raw or len(raw) > MAX_BYTES or now.tzinfo is None:
        raise ScheduleError("invalid_schedule")
    try:
        document = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ScheduleError("invalid_schedule") from None
    if (
        not isinstance(document, dict)
        or set(document) != {"version", "checked_at", "fixtures"}
        or type(document["version"]) is not int
        or document["version"] != 1
    ):
        raise ScheduleError("invalid_schedule")
    checked = _instant(document["checked_at"])
    if checked > now:
        raise ScheduleError("future_schedule_snapshot")
    fixtures = document["fixtures"]
    if not isinstance(fixtures, list) or len(fixtures) > MAX_ROWS:
        raise ScheduleError("invalid_schedule")
    seen: set[str] = set()
    out = []
    for raw_fixture in fixtures:
        row, starts = _fixture(raw_fixture)
        if row["id"] in seen:
            raise ScheduleError("duplicate_fixture")
        seen.add(row["id"])
        order = starts.astimezone(UTC) if starts is not None else datetime.max.replace(tzinfo=UTC)
        row["past_start"] = starts is not None and starts < now
        out.append((order, row["id"], row))
    return {"checked_at": checked.isoformat(), "basis": "supplied_snapshot", "fixtures": [row for _, _, row in sorted(out)]}
