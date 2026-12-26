"""Owner-controlled itinerary entries, exact offset times and explicit travel buffer assumptions."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from decimal import Decimal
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


def _check_extras(row: dict[str, Any]) -> None:
    """Coordinates and a booking document are each all or nothing."""
    keys = set(row)
    if keys & PLACE_FIELDS:
        if not keys >= PLACE_FIELDS:
            raise ValueError("incomplete coordinates")
        for name, limit in (("lat", 90), ("lon", 180)):
            value = row[name]
            if type(value) not in (int, float) or not -limit <= value <= limit:
                raise ValueError("invalid coordinates")
        if type(row["speed_kmh"]) is not int or not 1 <= row["speed_kmh"] <= MAX_SPEED:
            raise ValueError("invalid speed assumption")
    if keys & EVIDENCE_FIELDS:
        if not keys >= EVIDENCE_FIELDS:
            raise ValueError("incomplete evidence")
        ident, version, name = row["evidence_id"], row["evidence_version"], row["evidence_name"]
        if not (isinstance(ident, str) and EVIDENCE_ID.match(ident) and isinstance(version, str) and EVIDENCE_VERSION.match(version)):
            raise ValueError("invalid evidence")
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > MAX_SOURCE:
            raise ValueError("invalid evidence name")


def distance_km(first: dict[str, Any], second: dict[str, Any]) -> float | None:
    """The straight-line (great circle) distance between two stops that both have coordinates. Never a route."""
    if "lat" not in first or "lat" not in second:
        return None
    a, b = radians(first["lat"]), radians(second["lat"])
    across = radians(second["lon"] - first["lon"])
    half = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(across / 2) ** 2
    return 2 * EARTH_KM * asin(min(1.0, sqrt(half)))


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
        _check_extras(row)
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


# The owner's own travel quotes and booking confirmations, read from labelled lines only. A missing, repeated or ambiguous figure is not guessed.
TRAVEL_PAPER_WORDS = ("quote", "quotation", "offer", "offerte", "booking", "reservation", "ticket", "boarding", "confirmation")
MAX_TRAVEL_PAPERS = 100
_BOOKING = re.compile(r"\b(?:booking confirmation|reservation|e-ticket|ticket|boarding pass)\b", re.I)
_QUOTE = re.compile(r"\b(?:quote|quotation|offer|offerte)\b", re.I)
_TRAVEL = re.compile(r"\b(?:travel|trip|flight|hotel|train|ferry|bus|rail|stay)\b", re.I)
_LABELS = {
    "provider": frozenset({"provider", "supplier", "airline", "hotel", "operator", "from"}),
    "total": frozenset({"total", "total price", "price", "total paid"}),
    "per_person": frozenset({"price per person", "fare per person"}),
    "reference": frozenset({"reference", "booking reference", "confirmation number"}),
    "free_until": frozenset({"free cancellation until"}),
    "refund_until": frozenset({"refund until", "refundable until"}),
    "fee": frozenset({"cancellation fee", "refund fee"}),
    "refundable": frozenset({"refundable", "refund terms"}),
}


def travel_paper(source_id: str, version: str, name: str, text: str) -> tuple[str, dict[str, Any] | None] | None:
    """(kind, facts) for a travel quote or booking confirmation; facts is None when it does not state one clear price; None for other documents."""
    from .finance_review import _LABELLED, HEADING_LINES, MAX_SCANNED, _clean, _day, _money  # imported here: records imports this module

    heading = " ".join([line for line in text[:MAX_SCANNED].splitlines() if line.strip()][:HEADING_LINES])
    if _BOOKING.search(heading):
        kind = "booking"
    elif _QUOTE.search(heading) and _TRAVEL.search(heading):
        kind = "quote"
    else:
        return None
    found: dict[str, list[tuple[str, int, str]]] = {key: [] for key in _LABELS}
    for match in _LABELLED.finditer(text[:MAX_SCANNED]):
        label = match.group(1).strip().casefold()
        for key, names in _LABELS.items():
            if label in names:
                found[key].append((match.group(2), text.count("\n", 0, match.start()) + 1, match.group(0)))
    if any(len(values) > 1 for values in found.values()) or len(found["total"]) + len(found["per_person"]) != 1:
        return kind, None
    one = {key: values[0][0] for key, values in found.items() if values}
    price = _money(one.get("total") or one["per_person"])
    fee = _money(one["fee"]) if "fee" in one else None
    until_text = one.get("free_until") or one.get("refund_until")
    until = _day(until_text) if until_text else None
    if (
        price is None
        or ("fee" in one and (fee is None or fee[1] != price[1]))
        or (until_text and until is None)
        or ("free_until" in one and "refund_until" in one)
    ):
        return kind, None
    refundable = one.get("refundable", "").strip().casefold()
    used = sorted({(values[0][1], _clean(values[0][2], 200)) for values in found.values() if values})
    return kind, {
        "source_id": source_id,
        "version": version,
        "name": _clean(name) or "Checked scan",
        "kind": kind,
        "provider": _clean(one.get("provider", "")),
        "reference": _clean(one.get("reference", "")),
        "currency": price[1],
        "stated": str(price[0]),
        "per_person": "per_person" in one,
        "refund_until": until or "",
        "free_until": "free_until" in one,
        "cancel_fee": None if fee is None else str(fee[0]),
        "nonrefundable": refundable in ("no", "non-refundable", "nonrefundable", "not refundable"),
        "lines": [{"number": number, "text": line} for number, line in used],
    }


def _cancellation(facts: dict[str, Any], total: Decimal, cancel_on: str) -> tuple[str, str | None, str | None]:
    """(status, refund, loss) if cancelled on that day, only from what the document states."""
    if facts["nonrefundable"]:
        return "nonrefundable", "0", str(total)
    if facts["refund_until"]:
        if date.fromisoformat(cancel_on) > date.fromisoformat(facts["refund_until"]):
            return "window_passed", None, None
        fee = Decimal(facts["cancel_fee"]) if facts["cancel_fee"] is not None else (Decimal(0) if facts["free_until"] else None)
        if fee is not None and fee <= total:
            return "refundable", str(total - fee), str(fee)
    return "unknown", None, None


def travel_evidence(sources: Iterable[tuple[str, str, str, str]], travellers: int, cancel_on: str | None) -> dict[str, Any]:
    """Exact cost and refund figures of the owner's travel documents under their editable assumptions. Currencies are never added or compared."""
    from .finance_review import _clean

    quotes: list[dict[str, Any]] = []
    unread: list[dict[str, str]] = []
    for source_id, version, name, text in sources:
        read = travel_paper(source_id, version, name, text)
        if read is None:
            continue
        kind, facts = read
        if facts is None:
            unread.append({"source_id": source_id, "name": _clean(name) or "Checked scan", "kind": kind})
            continue
        total = Decimal(facts["stated"]) * (travellers if facts["per_person"] else 1)
        status, refund, loss = _cancellation(facts, total, cancel_on) if cancel_on else ("not_asked", None, None)
        del facts["free_until"], facts["nonrefundable"], facts["cancel_fee"]
        quotes.append(facts | {"total": str(total), "cancellation": status, "refund": refund, "loss": loss})
    lowest = []
    for currency in sorted({q["currency"] for q in quotes if q["kind"] == "quote"}):
        same = [q for q in quotes if q["currency"] == currency and q["kind"] == "quote"]
        least = min(Decimal(q["total"]) for q in same)
        lowest += [q["source_id"] for q in same if len(same) > 1 and Decimal(q["total"]) == least]
    return {"travellers": travellers, "quotes": quotes, "unread": unread, "lowest_ids": lowest, "computed_by_code": True}
