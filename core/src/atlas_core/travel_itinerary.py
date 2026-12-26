"""Owner-controlled itinerary entries, exact offset times and explicit travel buffer assumptions."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

MAX_BYTES = 16_384
MAX_ENTRIES = 40
MAX_BUFFER = 360
MAX_TITLE = 150
MAX_PLACE = 220
MAX_SOURCE = 120  # SCR-05: a source label only, the text of the supplied quote's source; never a link or a fetched address
IDENT = re.compile(r"[a-z0-9-]{1,48}\Z")
FIELDS = {"id", "title", "starts", "ends", "place", "buffer_minutes"}
OPTIONAL_FIELDS = {"source"}  # SCR-05: optional; an entry saved before this field existed stays valid


def instant(value: str) -> datetime:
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


def validate_wire(raw: str, trip_start: str, trip_end: str) -> list[dict[str, Any]]:
    if len(raw.encode("utf-8")) > MAX_BYTES:
        raise ValueError("itinerary too large")
    rows = json.loads(raw)
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise ValueError("invalid itinerary")
    lower, upper = instant(trip_start), instant(trip_end) if trip_end else None
    keys = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or not FIELDS <= set(row) <= FIELDS | OPTIONAL_FIELDS
            or not isinstance(row["id"], str)
            or not IDENT.fullmatch(row["id"])
            or row["id"] in keys
        ):
            raise ValueError("invalid entry")
        keys.add(row["id"])
        for name, cap in (("title", MAX_TITLE), ("place", MAX_PLACE)):
            value = row[name]
            if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > cap:
                raise ValueError("invalid text")
        if "source" in row:
            _check_source(row["source"])
        start, end = instant(row["starts"]), instant(row["ends"])
        if end <= start or start < lower or (upper is not None and end > upper):
            raise ValueError("entry outside trip or invalid range")
        if type(row["buffer_minutes"]) is not int or not 0 <= row["buffer_minutes"] <= MAX_BUFFER:
            raise ValueError("invalid transfer assumption")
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
            elif j == 0 and arrival < end + timedelta(minutes=following["buffer_minutes"]):
                found.append({"first": current["id"], "second": following["id"], "kind": "transfer_buffer"})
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
