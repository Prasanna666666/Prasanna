"""UC-018 / SCR-03: the dated history of one health measure, read page by page from the owner's own records. Every figure is made by code.

A page carries each reading's exact stored value, a rounded display value, its unit, its time, its basis and the record it came from. A reading that
looks like a typing or unit mistake is marked and never changed, dropped or replaced. The marks use broad physical limits and the owner's own other
readings; they are not a healthy range and say nothing about health. Days without readings are reported as gaps. A comparison is stated only for two
different dates whose readings are consistent and not marked. Nothing here advises, predicts, diagnoses or writes.

SCR-03 goals: the owner sets a target for a measure they already record (nutrition or fitness). `goal_progress` compares the stored readings with it.
The target is the owner's own number; nothing here says what a good target is.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import pairwise
from statistics import median, median_low
from typing import Any

from .errors import CoreError
from .health_calc import HEALTH_DOMAIN, KNOWN_SOURCES, boundaries, utc_recorded_date
from .records import Record

PAGE_READINGS = 500
UNMARKED_PLACES = 2  # decimal places shown for a measure with no entry below
MIN_COMPARED = 5  # fewer readings than this cannot show that one of them is unlike the others
UNLIKE_FACTOR = 3  # more than three times, or less than a third of, the owner's own median
QUIET_DAYS = 7  # a break of a week or less is never called a gap
QUIET_FACTOR = 3  # nor is one within three times the owner's usual spacing
NAMED_GAPS = 3  # the longest breaks named for the whole period, whatever page is shown


@dataclass(frozen=True)
class Limits:
    """Broad physical limits for spotting a mistyped value or a wrong unit. Not a healthy range."""

    low: Decimal
    high: Decimal
    places: int  # decimal places worth showing
    steady: bool = True  # readings of this measure stay near each other, so one far from the rest is worth a second look


def _limits(low: str, high: str, places: int, *, steady: bool = True) -> Limits:
    return Limits(Decimal(low), Decimal(high), places, steady)


_WEIGHT = {"kg": _limits("1", "650", 1), "lb": _limits("2", "1433", 1)}
_PULSE_UNITS = ("bpm", "count/min", "beats/min", "/min")
_PULSE = {unit: _limits("20", "300", 0, steady=False) for unit in _PULSE_UNITS}
_RESTING = {unit: _limits("20", "300", 0) for unit in _PULSE_UNITS}
_GLUCOSE = {"mg/dl": _limits("10", "1500", 0), "mmol/l": _limits("0.5", "83", 1)}
_TEMPERATURE = {unit: _limits("25", "45", 1) for unit in ("°c", "c")} | {unit: _limits("77", "113", 1) for unit in ("°f", "f")}
_OXYGEN = {"%": _limits("30", "100", 0)}
KNOWN: dict[str, dict[str, Limits]] = {
    "weight": _WEIGHT,
    "body weight": _WEIGHT,
    "body mass": _WEIGHT,
    "heart rate": _PULSE,
    "pulse": _PULSE,
    "resting heart rate": _RESTING,
    "glucose": _GLUCOSE,
    "blood glucose": _GLUCOSE,
    "temperature": _TEMPERATURE,
    "body temperature": _TEMPERATURE,
    "blood oxygen": _OXYGEN,
    "oxygen saturation": _OXYGEN,
    "spo2": _OXYGEN,
    "systolic": {"mmhg": _limits("40", "350", 0)},
    "systolic blood pressure": {"mmhg": _limits("40", "350", 0)},
    "diastolic": {"mmhg": _limits("20", "250", 0)},
    "diastolic blood pressure": {"mmhg": _limits("20", "250", 0)},
    "height": {"cm": _limits("30", "275", 0), "m": _limits("0.3", "2.75", 2)},
    "steps": {unit: _limits("0", "250000", 0, steady=False) for unit in ("count", "steps")},
    "sleep": {unit: _limits("0", "24", 1, steady=False) for unit in ("h", "hours")},
}


GOAL_KINDS = ("latest", "daily")  # the newest reading against the target, or each day's total against it
GOAL_DIRECTIONS = ("at_least", "at_most")
GOAL_DAYS = 7
SUMMED = ("steps", "sleep")  # the only measures with an entry above whose readings add up over a day


def _plain_name(measure: str) -> str:
    return " ".join(measure.partition(",")[0].partition("(")[0].split()).casefold()


def goal_target(raw: str) -> Decimal | None:
    """The owner's typed target: a plain positive number of up to 12 digits, or None."""
    try:
        value = Decimal(raw.strip())
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0 or len(value.as_tuple().digits) > 12 or not Decimal("0.000001") <= value < Decimal(10**12):  # noqa: PLR2004
        return None
    return value


def can_total(measure: str, unit: str) -> bool:
    """A day's readings of a weight or a pulse cannot be added up. A measure with no entry (protein, energy, water) can."""
    return limits_for(measure, unit) is None or _plain_name(measure) in SUMMED


def _met(value: Decimal, target: Decimal, direction: str) -> bool:
    return value >= target if direction == "at_least" else value <= target


def _latest_progress(goal: dict[str, str], usable: list[tuple[str, Decimal]], complete: bool) -> dict[str, Any]:
    target, direction = Decimal(goal["target"]), goal["direction"]
    before = [item for item in usable if item[0] <= goal["set_on"]]
    start = before[-1] if before else (usable[0] if complete else None)
    when, latest = usable[-1]
    met = _met(latest, target, direction)
    out: dict[str, Any] = {"state": "measured", "latest": format(latest, "f"), "latest_date": when, "met": met}
    if not met:
        out["remaining"] = format(abs(target - latest), "f")
    if start is None:
        return {**out, "start": None}
    out |= {"start": format(start[1], "f"), "start_date": start[0], "change": format(latest - start[1], "f")}
    if not _met(start[1], target, direction):
        share = min(max((latest - start[1]) / (target - start[1]), Decimal(0)), Decimal(1))
        out["percent"] = int((share * 100).quantize(Decimal(1), rounding=ROUND_DOWN))
    return out


def _daily_progress(goal: dict[str, str], usable: list[tuple[str, Decimal]], today: date) -> dict[str, Any]:
    target, direction = Decimal(goal["target"]), goal["direction"]
    totals: dict[str, Decimal] = {}
    for when, value in usable:
        totals[when] = totals.get(when, Decimal(0)) + value
    days = [(today - timedelta(days=back)).isoformat() for back in range(GOAL_DAYS - 1, -1, -1)]
    rows = [
        {"date": day, **({"total": format(totals[day], "f"), "met": _met(totals[day], target, direction)} if day in totals else {"total": None})}
        for day in days
    ]
    recorded = [row for row in rows if row["total"] is not None]
    if not recorded:
        return {"state": "no_readings", "days": rows}
    return {"state": "daily", "days": rows, "recorded": len(recorded), "met_days": sum(1 for row in recorded if row["met"])}


def goal_progress(goal: dict[str, str], readings: list[dict[str, Any]], today: date, *, complete: bool = True) -> dict[str, Any]:
    """Progress from the stored readings, as `history_page` returns them. A marked reading is left out and counted; a day with no reading is
    neither met nor missed. `complete` is False when older readings were not read, so no starting value is guessed from the rest."""
    ordered = sorted(readings, key=lambda row: str(row["observed_at"]))
    usable = [(str(row["observed_at"])[:10], Decimal(row["value"])) for row in ordered if "quality" not in row]
    left_out = sum(1 for row in readings if "quality" in row)
    out: dict[str, Any] = {"state": "no_readings"}
    if goal["kind"] == "daily":
        out = _daily_progress(goal, usable, today)
    elif usable:
        out = _latest_progress(goal, usable, complete)
    return {**out, "left_out": left_out, "computed_by_code": True}


MAX_GOALS = 12


def goal_readings(records: Iterable[Record], measure: str, unit: str) -> list[dict[str, Any]]:
    """Every reading of one measure, oldest first, with the same quality mark the history page shows."""
    every, _undated = _rows(records, measure, unit)
    known = limits_for(measure, unit)
    compared = known is not None and known.steady and len(every) >= MIN_COMPARED
    middle = Decimal(median(row.value for row in every)) if compared else None
    marked = ((row, quality_mark(known, row.value, middle)) for row in every)
    return [{"observed_at": row.when, "value": format(row.value, "f"), **({"quality": mark} if mark else {})} for row, mark in marked]


def goal_status(goal: dict[str, str], records: Iterable[Record], today: date) -> dict[str, Any]:
    """One goal with its progress and what that progress amounts to, all by code."""
    progress = goal_progress(goal, goal_readings(records, goal["measure"], goal["unit"]), today)
    if progress["state"] == "no_readings":
        finding = "no_recent_readings"
    else:
        met = progress["met_days"] == progress["recorded"] if goal["kind"] == "daily" else progress["met"]
        finding = "met" if met else "behind"
    return {"goal": goal, "progress": progress, "finding": finding}


def limits_for(measure: str, unit: str) -> Limits | None:
    """The entry for a measure the owner may have qualified, such as "Weight, morning"."""
    return KNOWN.get(_plain_name(measure), {}).get(unit.strip().casefold())


def display_value(measure: str, unit: str, value: Decimal) -> str:
    """The value as shown: rounded half-up only when it carries more decimals than the measure needs. The exact value is always kept beside it."""
    known = limits_for(measure, unit)
    places = known.places if known is not None else UNMARKED_PLACES
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -places:
        value = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        value = abs(value) if value.is_zero() else value
    return format(value, "f")


TREND_DAYS = 30  # the window of the page's health trend
TREND_BLOCK = 7  # the trend shows the mean of each block of this many days
TREND_MIN = 7  # fewer readings of the chosen measure in the window give no trend


def thirty_day_trend(records: Iterable[Record], today: date) -> dict[str, Any]:
    """The 30-day trend of the measure with the most readings in the window, as the mean of each 7-day block (computed by code, rounded only as the measure
    is shown). Needs at least TREND_MIN readings of that measure; otherwise {}. A block with no reading is reported as empty, never filled in."""
    start = today - timedelta(days=TREND_DAYS - 1)
    groups: dict[tuple[str, str], list[tuple[date, Decimal]]] = {}
    for record in records:
        if record.domain != HEALTH_DOMAIN:
            continue
        try:
            day = date.fromisoformat(utc_recorded_date(record.date)[:10])
            value = Decimal(record.fields["value"])
        except (ValueError, KeyError, InvalidOperation):
            continue
        if start <= day <= today:
            groups.setdefault((record.fields["measure"], record.fields["unit"]), []).append((day, value))
    if not groups:
        return {}
    (measure, unit), rows = max(groups.items(), key=lambda item: (len(item[1]), item[0]))
    if len(rows) < TREND_MIN:
        return {}
    blocks: list[dict[str, Any]] = []
    for index in range(-(-TREND_DAYS // TREND_BLOCK)):
        first = start + timedelta(days=index * TREND_BLOCK)
        last = min(first + timedelta(days=TREND_BLOCK - 1), today)
        values = [value for day, value in rows if first <= day <= last]
        mean = sum(values, Decimal(0)) / len(values) if values else None
        blocks.append(
            {
                "from": first.isoformat(),
                "through": last.isoformat(),
                "count": len(values),
                "mean": display_value(measure, unit, mean) if mean is not None else None,
            }
        )
    return {"measure": measure, "unit": unit, "readings": len(rows), "blocks": blocks}


def quality_mark(known: Limits | None, value: Decimal, middle: Decimal | None) -> str | None:
    """Why a reading deserves a second look, or None. `middle` is the median of the owner's own readings, when there are enough to compare."""
    if known is None:
        return None
    if not known.low <= value <= known.high:
        return "outside_possible_range"
    if middle is not None and (value > middle * UNLIKE_FACTOR or value * UNLIKE_FACTOR < middle):
        return "unlike_other_readings"
    return None


@dataclass(frozen=True)
class _Row:
    when: str
    value: Decimal
    record: Record

    @property
    def day(self) -> date:
        """Return the calendar day of the reading."""
        return date.fromisoformat(self.when[:10])

    def compared(self) -> tuple[str, Decimal, str, str | None]:
        """Return the reading value with its basis, source label and time for comparison."""
        fields = self.record.fields
        return self.when, self.value, fields.get("basis", "unlabelled"), KNOWN_SOURCES.get(fields.get("source", ""))


def _rows(records: Iterable[Record], measure: str, unit: str) -> tuple[list[_Row], int]:
    """The measure's readings, oldest first, and how many carry no readable date (counted, never placed on a day)."""
    rows, undated = [], 0
    for record in records:
        if record.domain != HEALTH_DOMAIN or (record.fields["measure"], record.fields["unit"]) != (measure, unit):
            continue
        row = _Row(utc_recorded_date(record.date), Decimal(record.fields["value"]), record)
        try:
            _ = row.day
        except ValueError:
            undated += 1
            continue
        rows.append(row)
    rows.sort(key=lambda row: row.when)
    return rows, undated


def _gaps(rows: list[_Row]) -> tuple[dict[str, int], int, int, list[dict[str, Any]]]:
    """Record id of the first reading after each gap, with the days since the reading before it; the number of days a break must exceed; how many
    breaks there are in the whole period; and the longest of them, named by day. Every break counts, whichever page is shown."""
    spacing = [(later.day - earlier.day).days for earlier, later in pairwise(rows)]
    apart = [days for days in spacing if days]
    limit = max(QUIET_DAYS, QUIET_FACTOR * median_low(apart)) if apart else QUIET_DAYS
    breaks = [(earlier, later, days) for (earlier, later), days in zip(pairwise(rows), spacing, strict=True) if days > limit]
    named = [
        {"from": earlier.when[:10], "to": later.when[:10], "days": days} for earlier, later, days in sorted(breaks, key=lambda item: -item[2])[:NAMED_GAPS]
    ]
    return {later.record.record_id: days for _earlier, later, days in breaks}, limit, len(breaks), named


def _endpoint(row: _Row) -> dict[str, Any]:
    """A reading the comparison rests on, with its own record and source, whichever page it is on."""
    _when, value, basis, source = row.compared()
    return {
        "record_id": row.record.record_id,
        "date": row.when[:10],
        "value": format(value, "f"),
        "basis": basis,
        **({"source": source} if source is not None else {}),
    }


def _trend(rows: list[_Row], marks: Mapping[str, str]) -> dict[str, Any]:
    if len(rows) == 1:
        return {"state": "one_reading"}
    ends = (rows[0], rows[-1])
    if ends[0].day != ends[1].day and any(row.record.record_id in marks for row in ends):
        return {"state": "unusual_endpoint"}
    trend = boundaries([row.compared() for row in rows])
    if trend["state"] == "recorded_change":
        trend = {**trend, "first": _endpoint(rows[0]), "latest": _endpoint(rows[-1])}
    return trend


def _reading(row: _Row, mark: str | None, gap: int | None) -> dict[str, Any]:
    fields = row.record.fields
    _when, value, basis, source = row.compared()
    shown = display_value(fields["measure"], fields["unit"], value)
    return {
        "record_id": row.record.record_id,
        "observed_at": row.when.replace(".000000", ""),
        "value": format(value, "f"),
        "display": shown,
        "display_is_rounded": Decimal(shown) != value,
        "basis": basis,
        **({"source": source} if source is not None else {}),
        **({"quality": mark} if mark is not None else {}),
        **({"gap_before_days": gap} if gap is not None else {}),
    }


def _day(raw: str | None) -> date | None:
    try:
        return date.fromisoformat(raw) if raw is not None else None
    except ValueError:
        raise CoreError("invalid_request") from None


def _revision(every: list[_Row], undated: int, request: dict[str, Any], grant: str) -> str:
    """A cursor is good only for the same question, under the same grant, over the same readings. The readings are every reading of the measure,
    not only the chosen period: the quality marks and the middle they are judged against come from all of them, so a correction outside the period
    can change a mark inside it."""
    asked = {key: value for key, value in request.items() if key != "cursor"}
    seen = [(row.when, format(row.value, "f"), row.record.record_id, sorted(row.record.fields.items())) for row in every]
    return hashlib.sha256(json.dumps([grant, asked, undated, seen], sort_keys=True).encode()).hexdigest()


def _cursor_offset(cursor: str, revision: str, total: int) -> int | None:
    """The row a page cursor resumes at, or None when the cursor is for an older revision or past the end."""
    start, _, seen = cursor.partition(":")
    offset = int(start)
    if seen != revision or offset >= total:
        return None
    return offset


def _page_readings(rows: list[Any], marks: Mapping[str, Any], offset: int, head: dict[str, Any], revision: str) -> dict[str, Any]:
    """The page of readings, newest first, with the trend, coverage and gap figures for the whole chosen period."""
    gap_days, limit, breaks, named = _gaps(rows)
    newest_first = rows[::-1][offset : offset + PAGE_READINGS]
    after = offset + len(newest_first)
    return {
        **head,
        "trend": _trend(rows, marks),
        "coverage": {"first": rows[0].when[:10], "last": rows[-1].when[:10], "days": len({row.when[:10] for row in rows})},
        "gaps": {"count": breaks, "longest": named},
        "gap_rule_days": limit,
        "readings": [_reading(row, marks.get(row.record.record_id), gap_days.get(row.record.record_id)) for row in newest_first],
        "next_cursor": f"{after}:{revision}" if after < len(rows) else None,
    }


def _page_position(request: dict[str, Any], every: list[Any], undated: int, grant: str, total: int) -> tuple[str, int] | None:
    """The revision the page is read against and its offset: 0, or the offset a cursor resumes at. None when the cursor is stale."""
    revision, offset = _revision(every, undated, request, grant), 0
    if "cursor" in request:
        resumed = _cursor_offset(request["cursor"], revision, total)
        if resumed is None:
            return None
        offset = resumed
    return revision, offset


def history_page(records: Iterable[Record], request: dict[str, Any], grant: str) -> dict[str, Any]:
    """One page of readings, newest first. The figures beside the readings describe the whole chosen period, not only this page."""
    measure, unit = request["measure"], request["unit"]
    first, last = _day(request.get("first")), _day(request.get("last"))
    if first is not None and last is not None and first > last:
        raise CoreError("invalid_request")
    every, undated = _rows(records, measure, unit)
    known = limits_for(measure, unit)
    compared = known is not None and known.steady and len(every) >= MIN_COMPARED
    middle = Decimal(median(row.value for row in every)) if compared else None
    rows = [row for row in every if (first is None or row.day >= first) and (last is None or row.day <= last)]
    located = _page_position(request, every, undated, grant, len(rows))
    if located is None:
        return {"state": "changed"}
    revision, offset = located
    marks = {row.record.record_id: mark for row in rows if (mark := quality_mark(known, row.value, middle)) is not None}
    head = {
        "state": "ready" if rows else "empty",
        "measure": measure,
        "unit": unit,
        "total": len(rows),
        "offset": offset,
        "flagged": len(marks),
        "undated": undated,
        "quality_check": _quality_check(known, middle),
        "computed_by_code": True,
    }
    if not rows:
        return {**head, "readings": [], "next_cursor": None}
    return _page_readings(rows, marks, offset, head, revision)


def _quality_check(known: Limits | None, middle: Decimal | None) -> dict[str, Any]:
    if known is None:
        return {"state": "not_checked"}
    limits = {"state": "checked", "low": format(known.low, "f"), "high": format(known.high, "f")}
    return limits if middle is None else {**limits, "median": format(middle, "f")}
