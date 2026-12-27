"""Read-only energy exploration of already-authorised, normalised meter reports.

A daily energy value exists only where the bridge supplied a complete measured day.
The existing report's estimates and uncovered duration apply to its whole window,
never to a selected subset. Scenario projections are separate owner assumptions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .home_energy import MAX_METERS, MAX_WINDOW, EnergyReportError, _instant

_ID = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_AMOUNT = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,6})?\Z")
MAX_DAYS = MAX_WINDOW.days + 1
MAX_WH = 2_500 * 10**12
_CENT = Decimal("0.01")


def day_value(raw: object) -> date:
    """Convert a raw value to a date, raising an error when it is not a valid day."""
    if not isinstance(raw, str) or not _DAY.fullmatch(raw):
        raise EnergyReportError("invalid_date")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise EnergyReportError("invalid_date") from exc


def decimal_value(raw: str, maximum: str) -> Decimal:
    """Bounded decimal input; no floating point, exponent or non-finite numbers."""
    if not isinstance(raw, str) or not _AMOUNT.fullmatch(raw):
        raise EnergyReportError("invalid_number")
    value = Decimal(raw)
    if value > Decimal(maximum):
        raise EnergyReportError("invalid_number")
    return value


def _integer(raw: Any, maximum: int) -> int:
    if type(raw) is not int or not 0 <= raw <= maximum:
        raise EnergyReportError("invalid_summary")
    return raw


@dataclass(frozen=True)
class Meter:
    """A smart meter: its identity and the measured watt-hours for each day."""

    identity: str
    measured_wh: int
    estimated_wh: int
    measured_seconds: int
    estimated_seconds: int
    missing_seconds: int
    measured_days: tuple[tuple[date, int], ...]


@dataclass(frozen=True)
class Evidence:
    """Evidence for a measurement: the start and end of the period it covers."""

    starts_at: datetime
    ends_at: datetime
    days: tuple[date, ...]
    meters: tuple[Meter, ...]

    def select(self, first: str = "", last: str = "") -> tuple[date, ...]:
        """Return the days of the meter between two optional day bounds."""
        start = day_value(first) if first else self.days[0]
        end = day_value(last) if last else self.days[-1]
        if start > end or start < self.days[0] or end > self.days[-1]:
            raise EnergyReportError("date_outside_report")
        return tuple(day for day in self.days if start <= day <= end)


def _meter(identity: str, item: dict[str, Any], starts: datetime, ends: datetime) -> Meter:
    seconds = (ends - starts) // timedelta(seconds=1)
    measured = _integer(item.get("measured_seconds"), seconds)
    estimated = _integer(item.get("estimated_seconds"), seconds)
    missing = _integer(item.get("missing_seconds"), seconds)
    measured_wh = _integer(item.get("measured_wh"), MAX_WH)
    estimated_wh = _integer(item.get("estimated_wh"), MAX_WH)
    if measured + estimated + missing != seconds or (measured_wh and not measured) or (estimated_wh and not estimated):
        raise EnergyReportError("invalid_summary")
    days = item.get("measured_days", [])
    if not isinstance(days, list) or len(days) > MAX_DAYS:
        raise EnergyReportError("invalid_summary")
    complete: dict[date, int] = {}
    for row in days:
        if not isinstance(row, dict):
            raise EnergyReportError("invalid_summary")
        day = day_value(row.get("day"))
        begin = datetime.combine(day, time.min, tzinfo=UTC)
        if day in complete or not starts <= begin or not begin + timedelta(days=1) <= ends:
            raise EnergyReportError("invalid_summary")
        complete[day] = _integer(row.get("energy_wh"), MAX_WH)
    if sum(complete.values()) > measured_wh or len(complete) * 86_400 > measured:
        raise EnergyReportError("invalid_summary")
    return Meter(identity, measured_wh, estimated_wh, measured, estimated, missing, tuple(sorted(complete.items())))


def report_evidence(report: dict[str, Any] | None) -> Evidence | None:
    """A missing/disconnected report is unavailable, not zero. Validate the existing summary again."""
    if not isinstance(report, dict) or report.get("status") != "available" or not isinstance(report.get("summary"), dict):
        return None
    item = report["summary"]
    start, end = _instant(item.get("starts_at")), _instant(item.get("ends_at"))
    if not timedelta() < end - start <= MAX_WINDOW:
        raise EnergyReportError("invalid_summary")
    first, last = start.date(), (end - timedelta(seconds=1)).date()
    days = tuple(date.fromordinal(n) for n in range(first.toordinal(), last.toordinal() + 1))
    devices = item.get("devices", [])
    if not isinstance(devices, list) or len(devices) > MAX_METERS:
        raise EnergyReportError("invalid_summary")
    meters = [_meter("whole", item, start, end)]
    identities = set()
    for device in devices:
        if not isinstance(device, dict):
            raise EnergyReportError("invalid_summary")
        identity = device.get("id")
        if not isinstance(identity, str) or not _ID.fullmatch(identity) or identity in identities:
            raise EnergyReportError("invalid_summary")
        identities.add(identity)
        meters.append(_meter(f"device:{identity}", device, start, end))
    return Evidence(start, end, days, tuple(meters))


@dataclass(frozen=True)
class Selection:
    """A selection of days from a meter with the measured watt-hours on them."""

    days: tuple[date, ...]
    actual: tuple[tuple[date, int], ...]
    missing: tuple[date, ...]

    @property
    def wh(self) -> int:
        """Return the total watt-hours of the selection."""
        return sum(wh for _, wh in self.actual)

    @property
    def kwh(self) -> Decimal:
        """Return the total energy of the selection in kilowatt-hours."""
        return Decimal(self.wh) / 1000


def select_days(meter: Meter, days: tuple[date, ...]) -> Selection:
    """Build a selection of the given days from a meter, keeping the days it measured."""
    actual = dict(meter.measured_days)
    return Selection(days, tuple((day, actual[day]) for day in days if day in actual), tuple(day for day in days if day not in actual))


def cost_estimate(kwh: Decimal, tariff: Decimal) -> Decimal:
    """Estimated variable energy charges only; no fixed charges or claimed bill."""
    return (kwh * tariff).quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Scenario:
    """Owner-entered rated watts and hours/day, not observed usage or thermostat prediction."""

    watts: Decimal
    usual_hours: Decimal
    proposed_hours: Decimal

    @classmethod
    def parse(cls, watts: str, usual: str, proposed: str) -> Scenario:
        """Parse a scenario from its watts, usual hours and proposed hours."""
        return cls(decimal_value(watts, "50000"), decimal_value(usual, "24"), decimal_value(proposed, "24"))

    def for_days(self, days: int) -> tuple[Decimal, Decimal]:
        """Return the usual and proposed energy in kilowatt-hours for a number of days."""
        if not 0 <= days <= MAX_DAYS:
            raise EnergyReportError("invalid_date")
        return self.watts * self.usual_hours * days / 1000, self.watts * self.proposed_hours * days / 1000
