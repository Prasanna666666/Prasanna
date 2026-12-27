"""Owner-authorised photo metadata timeline. Never reads pixels, paths, locations or albums."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .records import Record

MAX_INPUT = 5000
MAX_RECENT = 100
UNKNOWN = "unknown"  # the month group of photos whose date is unknown
PIXEL_SIZE = re.compile(r"[1-9][0-9]{0,5}x[1-9][0-9]{0,5}")
_CURSOR = re.compile(r"(?P<offset>0|[1-9][0-9]{0,8}):(?P<stamp>[0-9a-f]{64})")


class PhotoPageChanged(ValueError):
    """Raised when the photo page changes underneath a reader, so the page must be read again."""


def _in_filters(asset: dict[str, Any], month: str, filters: dict[str, str]) -> bool:
    """Whether one photo passes every filter the owner set."""
    return (
        filters.get("item", asset["id"]) == asset["id"]
        and ("at" not in filters or (asset["taken_at"] or "").replace("+00:00", "Z") == filters["at"])
        and filters.get("month", month) == month
        and filters.get("kind", asset["kind"]) == asset["kind"]
        and not (filters.get("favourite") == "true" and not asset["favourite"])
    )


def timeline(
    records: Iterable[Record], source_type: str, now: datetime, filters: dict[str, str], *, grant: str = "", input_capped: bool = False
) -> dict[str, Any]:
    """Group available metadata by UTC month; even a complete computation is not proof of total library coverage."""
    months: dict[str, Counter[str]] = {}
    seen, assets = set(), []
    for record in records:
        if record.domain != source_type or record.record_id in seen:
            continue
        seen.add(record.record_id)
        asset = _asset(record, now)
        if asset is None:
            continue
        month = asset["taken_at"][:7] if asset["taken_at"] else UNKNOWN
        if not _in_filters(asset, month, filters):
            continue
        months.setdefault(month, Counter())[asset["kind"]] += 1
        assets.append(asset)
    assets.sort(key=lambda row: (row["taken_at"] or "", row["id"]), reverse=True)
    paging = _paging(assets, filters, grant) if "item" not in filters else {}
    offset = paging.get("offset", 0)
    return {
        "state": "metadata_snapshot",
        **paging,
        "total_in_snapshot": len(assets),
        "input_capped": input_capped,  # PRD-Q09: true when the owner has more photos than the snapshot reads; never a silent cut
        "latest": assets[offset : offset + MAX_RECENT],
        "months": [{"month": month, "photos": counts["photo"], "videos": counts["video"]} for month, counts in _month_order(months)],
    }


def _month_order(months: dict[str, Counter[str]]) -> list[tuple[str, Counter[str]]]:
    """Newest month first; photos with an unknown date are listed last, as their own group (PHO-02: never placed by a guess)."""
    known = sorted((item for item in months.items() if item[0] != UNKNOWN), reverse=True)[:36]
    return [*known, (UNKNOWN, months[UNKNOWN])] if UNKNOWN in months else known


def _paging(assets: list[dict[str, Any]], filters: dict[str, str], grant: str) -> dict[str, Any]:
    cursor = filters.get("cursor")
    if len(assets) <= MAX_RECENT and not cursor:
        return {}
    stamp = hashlib.sha256(json.dumps([grant, {key: value for key, value in filters.items() if key != "cursor"}, assets], sort_keys=True).encode()).hexdigest()
    offset = 0
    if cursor:
        match = _CURSOR.fullmatch(cursor)  # a forged, negative or malformed token must never slice the list
        if match is None:
            raise PhotoPageChanged
        offset = int(match.group("offset"))
        if match.group("stamp") != stamp or offset >= len(assets) or offset % MAX_RECENT:
            raise PhotoPageChanged
    return {
        "offset": offset,
        "next_cursor": f"{offset + MAX_RECENT}:{stamp}" if offset + MAX_RECENT < len(assets) else None,
        "previous_cursor": f"{max(0, offset - MAX_RECENT)}:{stamp}" if offset else None,
    }


def _asset(record: Record, now: datetime) -> dict[str, Any] | None:
    fields = record.fields
    if fields.get("kind") not in ("photo", "video"):
        return None
    try:
        when = datetime.fromisoformat(fields.get("taken", "").replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        when = None  # missing or unreadable: the date is unknown (PHO-02), never guessed
    if when is not None and (when.utcoffset() is None or when > now):
        return None  # no zone or a future date: left out, as the snapshot contract has always said
    stamp = None if when is None else when.astimezone(UTC).replace(microsecond=0).isoformat()
    size = fields.get("size", "")
    asset: dict[str, Any] = {
        "id": "p" + hashlib.sha256(record.record_id.encode()).hexdigest()[:24],
        "taken_at": stamp,
        "kind": fields["kind"],
        "size": size if PIXEL_SIZE.fullmatch(size) else None,
        "favourite": fields.get("favourite") == "yes",
    }
    # PHO-01: the date's own source (EXIF capture time or the file's modified time) is kept with the photo; no readable date is "unknown"
    asset["date_source"] = "unknown" if stamp is None else fields.get("date_source", "file_modified")
    if fields.get("content_sha256"):
        asset["content_sha256"] = fields["content_sha256"]
    return asset
