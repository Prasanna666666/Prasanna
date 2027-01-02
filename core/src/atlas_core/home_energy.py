"""Normalise one meter's bounded energy intervals without inventing gaps or mixing estimates into measurements."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import groupby, pairwise
from typing import Any

MAX_WINDOW = timedelta(days=93)
MAX_INTERVALS = 2_500
MAX_INTERVAL_WH = 10**12
SECONDS_PER_DAY = 86_400


class EnergyReportError(ValueError):
    """The bridge did not supply a coherent, supported report."""


MIN_TIMESTAMP_CHARS = 19
MAX_TIMESTAMP_CHARS = 35


def _instant(value: Any) -> datetime:
    if not isinstance(value, str) or not MIN_TIMESTAMP_CHARS <= len(value) <= MAX_TIMESTAMP_CHARS:
        raise EnergyReportError("invalid_time")
    try:
        time = datetime.fromisoformat(value)
        if time.utcoffset() is None or time.microsecond:
            raise EnergyReportError("invalid_time")
        return time.astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise EnergyReportError("invalid_time") from error


def _seconds(window: timedelta) -> int:
    return window.days * 86_400 + window.seconds


@dataclass(frozen=True)
class Interval:
    """A time interval with a start and an end."""

    start: datetime
    end: datetime
    energy_wh: int
    quality: str


@dataclass(frozen=True)
class MeasuredComparison:
    """Comparison of measured energy before and after a split time."""

    split_at: datetime
    earlier_wh: int
    later_wh: int


@dataclass(frozen=True)
class EnergySummary:
    """Summary of energy over a period with its start, end and totals."""

    starts_at: datetime
    ends_at: datetime
    measured_wh: int
    estimated_wh: int
    measured_seconds: int
    estimated_seconds: int
    missing_seconds: int
    comparison: MeasuredComparison | None = None
    change_comparison: tuple[MeasuredComparison, int] | None = None
    measured_days: tuple[tuple[date, int], ...] = ()


def _interval(value: Any) -> Interval:
    if not isinstance(value, dict) or set(value) != {"starts_at", "ends_at", "energy_wh", "quality"}:
        raise EnergyReportError("invalid_interval")
    energy, quality = value["energy_wh"], value["quality"]
    if type(energy) is not int or not 0 <= energy <= MAX_INTERVAL_WH or quality not in ("measured", "estimated"):
        raise EnergyReportError("invalid_interval")
    return Interval(_instant(value["starts_at"]), _instant(value["ends_at"]), energy, quality)


def aggregate_energy(report: dict[str, Any], change_at: datetime | None = None) -> EnergySummary:
    """Input is one physical meter or one explicitly estimated series, not a combination of houses and devices.

    Bounds cover the requested report window. Each sample covers a half-open interval within it. Incomplete readings stay incomplete;
    comparisons are made in UTC so a daylight-saving transition is accounted for by its real elapsed duration.
    """
    if set(report) != {"starts_at", "ends_at", "intervals"}:
        raise EnergyReportError("invalid_report")
    start, end = _instant(report["starts_at"]), _instant(report["ends_at"])
    items = report["intervals"]
    if not timedelta() < end - start <= MAX_WINDOW or not isinstance(items, list) or len(items) > MAX_INTERVALS:
        raise EnergyReportError("invalid_report")
    rows = sorted((_interval(value) for value in items), key=lambda row: row.start)
    seconds: dict[str, int] = {"measured": 0, "estimated": 0}
    energy: dict[str, int] = {"measured": 0, "estimated": 0}
    previous_end = start
    for row in rows:
        if not previous_end <= row.start < row.end <= end:
            raise EnergyReportError("invalid_interval")
        seconds[row.quality] += _seconds(row.end - row.start)
        energy[row.quality] += row.energy_wh
        previous_end = row.end
    missing = _seconds(end - start) - sum(seconds.values())
    comparison = None if missing or seconds["estimated"] else _compare_measured(rows, start, end)
    change = None if change_at is None else _compare_around_change(rows, change_at)
    return EnergySummary(
        start, end, energy["measured"], energy["estimated"], seconds["measured"], seconds["estimated"], missing, comparison, change, _measured_days(rows)
    )


_ID = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
MAX_METERS = 8
MAX_COMFORT = 93
MIN_TEMP_TENTHS_C, MAX_TEMP_TENTHS_C = -500, 850
MAX_HUMIDITY_TENTHS_PERCENT = 1000


def bridge_energy(payload: dict[str, Any], change_at: datetime | None) -> tuple[EnergySummary, dict[str, Any]]:
    """Optional independent meter series and explicitly reported indoor observations, never allocations."""
    base = {key: value for key, value in payload.items() if key not in {"devices", "comfort"}}
    total = aggregate_energy(base, change_at)
    output: dict[str, Any] = {}
    if "devices" in payload:
        output["devices"] = _devices(payload["devices"], base)
    if "comfort" in payload:
        output["comfort"] = _comfort(payload["comfort"], total)
    return total, output


def _devices(raw: Any, base: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_METERS:
        raise EnergyReportError("invalid_devices")
    used: set[str] = set()
    result = []
    for record in raw:
        if not isinstance(record, dict) or set(record) != {"id", "intervals"}:
            raise EnergyReportError("invalid_devices")
        identity = record["id"]
        if not isinstance(identity, str) or not _ID.fullmatch(identity) or identity in used:
            raise EnergyReportError("invalid_devices")
        used.add(identity)
        values = aggregate_energy({**base, "intervals": record["intervals"]})
        result.append(
            {
                "id": identity,
                "measured_wh": values.measured_wh,
                "estimated_wh": values.estimated_wh,
                "measured_seconds": values.measured_seconds,
                "estimated_seconds": values.estimated_seconds,
                "missing_seconds": values.missing_seconds,
                "measured_days": [{"day": day.isoformat(), "energy_wh": energy} for day, energy in values.measured_days],
            }
        )
    return result


def _comfort(raw: Any, base: EnergySummary) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_COMFORT:
        raise EnergyReportError("invalid_comfort")
    records: dict[datetime, dict[str, Any]] = {}
    for record in raw:
        if not isinstance(record, dict) or set(record) != {"observed_at", "temperature_tenths_c", "humidity_tenths_percent", "quality"}:
            raise EnergyReportError("invalid_comfort")
        observed = _instant(record["observed_at"])
        temp, humidity = record["temperature_tenths_c"], record["humidity_tenths_percent"]
        if observed in records or not base.starts_at <= observed < base.ends_at:
            raise EnergyReportError("invalid_comfort")
        if (
            type(temp) is not int
            or not MIN_TEMP_TENTHS_C <= temp <= MAX_TEMP_TENTHS_C
            or type(humidity) is not int
            or not 0 <= humidity <= MAX_HUMIDITY_TENTHS_PERCENT
        ):
            raise EnergyReportError("invalid_comfort")
        if record["quality"] not in ("measured", "estimated"):
            raise EnergyReportError("invalid_comfort")
        records[observed] = {**record, "observed_at": observed.isoformat()}
    return [record for _, record in sorted(records.items())]


def _measured_days(rows: list[Interval]) -> tuple[tuple[date, int], ...]:
    """Only whole UTC days backed by contiguous measured intervals; never split a meter sample across midnight."""
    days = []
    for day, members in groupby(rows, key=lambda row: row.start.date()):
        day_rows = list(members)
        start, end = day_rows[0].start, day_rows[-1].end
        if start.hour or start.minute or start.second or _seconds(end - start) != SECONDS_PER_DAY:
            continue
        if not all(row.quality == "measured" for row in day_rows):
            continue
        if any(previous.end != nxt.start for previous, nxt in pairwise(day_rows)):
            continue
        days.append((day, sum(row.energy_wh for row in day_rows)))
    return tuple(days)


def _compare_measured(rows: list[Interval], start: datetime, end: datetime) -> MeasuredComparison | None:
    """Compare equal elapsed periods only when a real meter boundary splits them."""
    duration = _seconds(end - start)
    if duration % 2:
        return None
    mid = start + timedelta(seconds=duration // 2)
    if not any(row.end == mid for row in rows):
        return None
    return MeasuredComparison(mid, sum(row.energy_wh for row in rows if row.end <= mid), sum(row.energy_wh for row in rows if row.start >= mid))


def _measured_edges(rows: list[Interval], split: datetime, *, before: bool) -> dict[int, int]:
    """Cumulative measured energy to each reachable real meter boundary, without prorating intervals."""
    at, total = split, 0
    reachable: dict[int, int] = {}
    for row in reversed(rows) if before else rows:
        near, far = (row.end, row.start) if before else (row.start, row.end)
        if (before and near > split) or (not before and near < split):
            continue
        if at != near or row.quality != "measured":
            break
        total += row.energy_wh
        at = far
        reachable[_seconds(abs(at - split))] = total
    return reachable


def _compare_around_change(rows: list[Interval], split: datetime) -> tuple[MeasuredComparison, int] | None:
    earlier = _measured_edges(rows, split, before=True)
    later = _measured_edges(rows, split, before=False)
    span = max(earlier.keys() & later.keys(), default=0)
    if not span:
        return None
    return MeasuredComparison(split, earlier[span], later[span]), span
