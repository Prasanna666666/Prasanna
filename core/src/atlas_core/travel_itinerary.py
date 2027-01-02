"""Owner-controlled itinerary entries, exact offset times and explicit travel buffer assumptions."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt
from typing import Any

MAX_BYTES = 16_384
MAX_ENTRIES = 40
MAX_BUFFER = 360
MAX_TITLE = 150
MAX_PLACE = 220
MAX_SOURCE = 120  # SCR-05: a source label only, the text of the supplied quote's source; never a link or a fetched address
IDENT = re.compile(r"[a-z0-9-]{1,48}\Z")
FIELDS = {"id", "title", "starts", "ends", "place", "buffer_minutes"}
PLACE_FIELDS = {"lat", "lon", "speed_kmh"}  # SCR-05: the owner's own coordinates and assumed speed, given together
EVIDENCE_FIELDS = {"evidence_id", "evidence_version", "evidence_name"}  # SCR-05: one booking document of the owner's, by id and exact version
OPTIONAL_FIELDS = {"source"} | PLACE_FIELDS | EVIDENCE_FIELDS  # an entry saved before these fields existed stays valid
MAX_SPEED = 900
DEFAULT_SPEED = 30
EVIDENCE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
EVIDENCE_VERSION = re.compile(r"[0-9a-f]{64}\Z")
EARTH_KM = 6371.0


def instant(value: str) -> datetime:
    """Parse an ISO time string into a datetime, rejecting values that are not strings."""
    if not isinstance(value, str):
        raise ValueError("bad time")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None or stamp.microsecond:
        raise ValueError("time requires offset")
    return stamp


def _check_source(value: object) -> None:
    """SCR-05: the source is a label typed or copied from the owner's quote. It is kept as text; no address is opened or fetched."""
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > MAX_SOURCE or "://" in value or "www." in value.casefold():
        raise ValueError("invalid source label")


def _check_place(row: dict[str, Any], keys: set[str]) -> None:
    if not keys >= PLACE_FIELDS:
        raise ValueError("incomplete coordinates")
    for name, limit in (("lat", 90), ("lon", 180)):
        value = row[name]
        if type(value) not in (int, float) or not -limit <= value <= limit:
            raise ValueError("invalid coordinates")
    if type(row["speed_kmh"]) is not int or not 1 <= row["speed_kmh"] <= MAX_SPEED:
        raise ValueError("invalid speed assumption")


def _check_evidence(row: dict[str, Any], keys: set[str]) -> None:
    if not keys >= EVIDENCE_FIELDS:
        raise ValueError("incomplete evidence")
    ident, version, name = row["evidence_id"], row["evidence_version"], row["evidence_name"]
    if not (isinstance(ident, str) and EVIDENCE_ID.match(ident) and isinstance(version, str) and EVIDENCE_VERSION.match(version)):
        raise ValueError("invalid evidence")
    if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > MAX_SOURCE:
        raise ValueError("invalid evidence name")


def _check_extras(row: dict[str, Any]) -> None:
    """Coordinates and a booking document are each all or nothing."""
    keys = set(row)
    if keys & PLACE_FIELDS:
        _check_place(row, keys)
    if keys & EVIDENCE_FIELDS:
        _check_evidence(row, keys)


def distance_km(first: dict[str, Any], second: dict[str, Any]) -> float | None:
    """The straight-line (great circle) distance between two stops that both have coordinates. Never a route."""
    if "lat" not in first or "lat" not in second:
        return None
    a, b = radians(first["lat"]), radians(second["lat"])
    across = radians(second["lon"] - first["lon"])
    half = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(across / 2) ** 2
    return 2 * EARTH_KM * asin(min(1.0, sqrt(half)))


def _check_identity(row: dict[str, Any], keys: set[str]) -> None:
    if (
        not isinstance(row, dict)
        or not FIELDS <= set(row) <= FIELDS | OPTIONAL_FIELDS
        or not isinstance(row["id"], str)
        or not IDENT.fullmatch(row["id"])
        or row["id"] in keys
    ):
        raise ValueError("invalid entry")


def _check_texts(row: dict[str, Any]) -> None:
    for name, cap in (("title", MAX_TITLE), ("place", MAX_PLACE)):
        value = row[name]
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > cap:
            raise ValueError("invalid text")


def _check_range(row: dict[str, Any], lower: Any, upper: Any) -> None:
    start, end = instant(row["starts"]), instant(row["ends"])
    if end <= start or start < lower or (upper is not None and end > upper):
        raise ValueError("entry outside trip or invalid range")


def _check_buffer(row: dict[str, Any]) -> None:
    if type(row["buffer_minutes"]) is not int or not 0 <= row["buffer_minutes"] <= MAX_BUFFER:
        raise ValueError("invalid transfer assumption")


def validate_wire(raw: str, trip_start: str, trip_end: str) -> list[dict[str, Any]]:
    """Validate the itinerary wire text against the trip's start and end dates and return its rows."""
    if len(raw.encode("utf-8")) > MAX_BYTES:
        raise ValueError("itinerary too large")
    rows = json.loads(raw)
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise ValueError("invalid itinerary")
    lower, upper = instant(trip_start), instant(trip_end) if trip_end else None
    keys: set[Any] = set()
    for row in rows:
        _check_identity(row, keys)
        keys.add(row["id"])
        _check_texts(row)
        if "source" in row:
            _check_source(row["source"])
        _check_extras(row)
        _check_range(row, lower, upper)
        _check_buffer(row)
    return sorted(rows, key=lambda row: (instant(row["starts"]), row["id"]))


def conflicts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every overlap or insufficient owner-assumed buffer is visible, including nonadjacent overlaps."""
    found = []
    for i, current in enumerate(rows):
        end = instant(current["ends"])
        for j, following in enumerate(rows[i + 1 :]):
            arrival = instant(following["starts"])
            if arrival < end:
                found.append({"first": current["id"], "second": following["id"], "kind": "overlap"})
            elif j == 0:
                if arrival < end + timedelta(minutes=following["buffer_minutes"]):
                    found.append({"first": current["id"], "second": following["id"], "kind": "transfer_buffer"})
                away = distance_km(current, following)
                if away is not None and away / following["speed_kmh"] * 60 > (arrival - end).total_seconds() / 60:
                    found.append({"first": current["id"], "second": following["id"], "kind": "too_far"})
    return found


MOVE_MINUTES = (-60, -15, 15, 60)  # the owner's drag-free moves: one button per step, duration kept


def _stop(rows: list[dict[str, Any]], ident: str) -> dict[str, Any]:
    found = next((row for row in rows if row["id"] == ident), None)
    if found is None:
        raise ValueError("no such stop")
    return found


def moved(rows: list[dict[str, Any]], ident: str, minutes: int) -> list[dict[str, Any]]:
    """The stop moved earlier or later by a listed step; its duration and offset are kept. Range checks run in validate_wire."""
    if type(minutes) is not int or minutes not in MOVE_MINUTES:
        raise ValueError("invalid move")
    target = _stop(rows, ident)
    shift = timedelta(minutes=minutes)
    result = [dict(row) for row in rows]
    for row in result:
        if row["id"] == ident:
            row["starts"] = (instant(target["starts"]) + shift).isoformat()
            row["ends"] = (instant(target["ends"]) + shift).isoformat()
    return result


def placed_after_previous(rows: list[dict[str, Any]], ident: str) -> list[dict[str, Any]]:
    """Collision resolution: the stop starts after the stop before it ends plus its own transfer buffer, keeping its duration."""
    ordered = sorted(rows, key=lambda row: (instant(row["starts"]), row["id"]))
    position = next((index for index, row in enumerate(ordered) if row["id"] == ident), None)
    if position is None:
        raise ValueError("no such stop")
    if position == 0:
        raise ValueError("no earlier stop to follow")
    target = ordered[position]
    before = ordered[position - 1]
    start = instant(before["ends"]) + timedelta(minutes=target["buffer_minutes"])
    shift = start - instant(target["starts"])
    if shift <= timedelta(0):
        raise ValueError("no collision to resolve")
    result = [dict(row) for row in rows]
    for row in result:
        if row["id"] == ident:
            row["starts"] = (instant(row["starts"]) + shift).isoformat()
            row["ends"] = (instant(row["ends"]) + shift).isoformat()
    return result


def placed_after(rows: list[dict[str, Any]], ident: str, after: str) -> list[dict[str, Any]]:
    """Reorder: the stop starts when the chosen stop ends plus its own transfer buffer, keeping its duration. Range checks run in validate_wire."""
    target, before = _stop(rows, ident), _stop(rows, after)
    if ident == after:
        raise ValueError("a stop cannot follow itself")
    shift = instant(before["ends"]) + timedelta(minutes=target["buffer_minutes"]) - instant(target["starts"])
    result = [dict(row) for row in rows]
    for row in result:
        if row["id"] == ident:
            row["starts"] = (instant(row["starts"]) + shift).astimezone(instant(before["ends"]).tzinfo).isoformat()
            row["ends"] = (instant(row["ends"]) + shift).astimezone(instant(before["ends"]).tzinfo).isoformat()
    return result
