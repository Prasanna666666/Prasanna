"""Owner-authorised photo metadata timeline. Never reads pixels, paths, locations or albums."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from .records import Record

MAX_INPUT = 5000
MAX_RECENT = 100
UNKNOWN = "unknown"  # the month group of photos whose date is unknown
PIXEL_SIZE = re.compile(r"[1-9][0-9]{0,5}x[1-9][0-9]{0,5}")
_CURSOR = re.compile(r"(?P<offset>0|[1-9][0-9]{0,8}):(?P<stamp>[0-9a-f]{64})")
PLACE_RADIUS_KM = 25.0  # a photo joins a place group when it is this close to the group's first photo
EARTH_RADIUS_KM = 6371.0
MAX_NAMED = 12  # the place groups the local model may name (the groups shown first); the rest are labelled by their dates
NAME_WORDS = 4  # a place name is a few words; a longer reply is not used
MAX_NAME = 60
EVENT_PHOTOS = 8  # a day with fewer photos is never an event
EVENT_TIMES = 2  # and it has at least this many times the photos of the owner's usual photo day
EVENT_DAYS_KNOWN = 5  # below this many photo days there is no usual day yet
MAX_EVENTS = 24
MAX_LAT, MAX_LON = 90.0, 180.0
PARTS_NEEDED = 2  # an `N|name` line has at least a number and a name
log = logging.getLogger(__name__)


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
    records: Iterable[Record],
    source_type: str,
    now: datetime,
    filters: dict[str, str],
    *,
    grant: str = "",
    input_capped: bool = False,
    namer: Callable[[list[str]], str] | None = None,
) -> dict[str, Any]:
    """Group available metadata by UTC month; even a complete computation is not proof of total library coverage. Photos with GPS are also
    grouped by place (`places`); `namer` is the local model's optional naming of the groups that carry no index place name."""
    months: dict[str, Counter[str]] = {}
    seen, assets, located = set(), [], []
    moments: list[tuple[str, str]] = []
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
        if asset["taken_at"]:
            moments.append((asset["taken_at"][:10], record.fields.get("place") or ""))
        geo = _geo(record.fields)
        if geo is not None:
            located.append((*geo, asset["taken_at"], record.fields.get("place") or None))
    assets.sort(key=lambda row: (row["taken_at"] or "", row["id"]), reverse=True)
    paging = _paging(assets, filters, grant) if "item" not in filters else {}
    offset = paging.get("offset", 0)
    return {
        "state": "metadata_snapshot",
        **paging,
        "total_in_snapshot": len(assets),
        "input_capped": input_capped,  # PRD-Q09: true when the owner has more photos than the snapshot reads; never a silent cut
        "latest": assets[offset : offset + MAX_RECENT],
        "places": place_groups(located, namer),
        "events": event_groups(moments),
        "months": [{"month": month, "photos": counts["photo"], "videos": counts["video"]} for month, counts in _month_order(months)],
    }


def _geo(fields: Mapping[str, str]) -> tuple[float, float] | None:
    """A photo's stored latitude and longitude, or None when it has no usable GPS."""
    try:
        lat, lon = float(fields["latitude"]), float(fields["longitude"])
    except (KeyError, ValueError):
        return None
    return (lat, lon) if math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= MAX_LAT and abs(lon) <= MAX_LON else None


def place_groups(located: Sequence[tuple[float, float, str | None, str | None]], namer: Callable[[list[str]], str] | None = None) -> list[dict[str, Any]]:
    """Photos with GPS grouped by place, locally: a photo joins the first group whose first photo is within PLACE_RADIUS_KM. A group takes the
    index's place name when its photos carry one; else the local model names it from its counts and dates (`namer`, sent no coordinates);
    else it is labelled by its dates ("Photos from March 2024"). Each row is a label, a photo count and how the label was made; no coordinates leave here."""
    groups: list[dict[str, Any]] = []
    cells: dict[
        tuple[int, int, int], list[int]
    ] = {}  # the groups whose first photo is in each cube of PLACE_RADIUS_KM, so a photo is compared with near ones only
    for lat, lon, taken, place in sorted(located, key=lambda row: (row[0], row[1], row[2] or "", row[3] or "")):
        cell = _cell(lat, lon)
        near = sorted(number for step in _AROUND for number in cells.get((cell[0] + step[0], cell[1] + step[1], cell[2] + step[2]), ()))
        for number in near:  # oldest group first: the same group the photo would join if every group were tried
            group = groups[number]
            if _km_between(group["lat"], group["lon"], lat, lon) <= PLACE_RADIUS_KM:
                group["members"].append((taken, place))
                break
        else:
            cells.setdefault(cell, []).append(len(groups))
            groups.append({"lat": lat, "lon": lon, "members": [(taken, place)]})
    groups.sort(key=lambda group: -len(group["members"]))  # stable: equal counts keep the group order of the sorted photos
    rows: list[dict[str, Any]] = []
    for group in groups:
        members = group["members"]
        names = Counter(place for _, place in members if place)
        dates = sorted(taken[:10] for taken, _ in members if taken)
        rows.append(
            {
                "label": names.most_common(1)[0][0] if names else None,
                "named_by": "index" if names else None,
                "photos": len(members),
                "dates": (dates[0], dates[-1]) if dates else None,
            }
        )
    unnamed = [index for index, row in enumerate(rows[:MAX_NAMED]) if row["label"] is None]
    if namer is not None and unnamed:
        facts = [f"{number}. {rows[index]['photos']} photos, {_span(rows[index]['dates'])}" for number, index in enumerate(unnamed, 1)]
        for number, name in _parse_names(_ask(namer, facts), len(unnamed)):
            rows[unnamed[number - 1]].update(label=name, named_by="model")
    return [{"label": row["label"] or _date_label(row["dates"]), "photos": row["photos"], "named_by": row["named_by"] or "dates"} for row in rows]


def event_groups(moments: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """PAGE-02: the outings and occasions in the photos, newest first: days in a row with clearly more photos than the owner's usual photo day. Each has its
    dates, its photo count and, where the index has it, the place most of its photos were taken at. Worked out from dates and names only; nothing is guessed."""
    per_day = Counter(day for day, _ in moments)
    if not per_day:
        return []
    usual = sorted(per_day.values())[len(per_day) // 2]
    busy = sorted(day for day, count in per_day.items() if count >= max(EVENT_PHOTOS, EVENT_TIMES * usual if len(per_day) >= EVENT_DAYS_KNOWN else 0))
    runs: list[list[str]] = []
    for day in busy:
        if runs and (date.fromisoformat(day) - date.fromisoformat(runs[-1][-1])).days <= 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    places: dict[str, list[str]] = {}
    for day, place in moments:
        if place:
            places.setdefault(day, []).append(place)
    events = []
    for run in runs[-MAX_EVENTS:]:  # only the newest are shown
        names = Counter(place for day in run for place in places.get(day, ()))
        events.append(
            {"first": run[0], "last": run[-1], "photos": sum(per_day[day] for day in run), "place": names.most_common(1)[0][0][:MAX_NAME] if names else ""}
        )
    return events[::-1]


def _ask(namer: Callable[[list[str]], str], facts: list[str]) -> str:
    """The local model's reply for the group facts; a failure or a refusal gives no names (the date labels stand)."""
    try:
        return namer(facts) or ""
    except Exception as error:  # noqa: BLE001 - the model is optional here: log the error class only, never the facts
        log.info("photo place naming unavailable: %s", type(error).__name__)
        return ""


def _parse_names(reply: str, count: int) -> list[tuple[int, str]]:
    """The model's `N|name` lines. A name is kept only when it is a few words and has no digit (no number the code did not compute)."""
    out = []
    for line in reply.splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < PARTS_NEEDED or not parts[0].rstrip(".").isdigit():
            continue
        number, name = int(parts[0].rstrip(".")), parts[1]
        if not 1 <= number <= count or not name or len(name.split()) > NAME_WORDS or any(ch.isdigit() for ch in name):
            continue
        out.append((number, name[:MAX_NAME]))
    return out


def _span(dates: tuple[str, str] | None) -> str:
    return "no date" if dates is None else f"{dates[0]} to {dates[1]}"


def _date_label(dates: tuple[str, str] | None) -> str:
    """ "Photos from March 2024", or "Photos from March 2024 to May 2024" across months; "Photos with no date" when none has a date."""
    if dates is None:
        return "Photos with no date"
    first, last = (date.fromisoformat(stamp) for stamp in dates)
    start = first.strftime("%B %Y")
    return f"Photos from {start}" if start == last.strftime("%B %Y") else f"Photos from {start} to {last.strftime('%B %Y')}"


_AROUND = tuple((x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1))


def _cell(lat: float, lon: float) -> tuple[int, int, int]:
    """The cube of PLACE_RADIUS_KM a point on the globe is in. Two points within that distance are in the same or a touching cube (poles and date line too)."""
    p, q = math.radians(lat), math.radians(lon)
    scale = EARTH_RADIUS_KM / PLACE_RADIUS_KM
    return math.floor(scale * math.cos(p) * math.cos(q)), math.floor(scale * math.cos(p) * math.sin(q)), math.floor(scale * math.sin(p))


def _km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, a)))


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
