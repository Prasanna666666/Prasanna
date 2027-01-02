"""Read-only portfolio returns from explicit valuations at every external cash flow."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Any

from .investment_snapshot import BASIS_POINTS, AllocationSnapshot, SnapshotError

MAX_PERIODS = 120
MAX_AMOUNT = 10**15
MAX_BENCHMARK_LABEL = 64
_FIELDS = {"start", "end", "opening_minor", "before_flow_minor", "external_flow_minor"}


@dataclass(frozen=True)
class Drawdown:
    """A drawdown: its size in basis points and the peak date it started from."""

    drop_bps: int
    peak: str | None
    trough: str | None


@dataclass(frozen=True)
class Performance:
    """Performance over a period: its start, end and returns."""

    start: str
    end: str
    currency: str
    period_count: int
    return_bps: int
    net_external_flow_minor: int
    deposited_minor: int
    withdrawn_minor: int
    value_change_excluding_flows_minor: int
    drawdown: Drawdown


def _date(value: Any) -> date:
    try:
        if isinstance(value, str):
            day = date.fromisoformat(value)
            if day.isoformat() == value:
                return day
    except ValueError:
        pass
    raise SnapshotError("invalid_performance_date")


def _amount(value: Any, minimum: int) -> int:
    if type(value) is not int or not minimum <= value <= MAX_AMOUNT:
        raise SnapshotError("invalid_performance_amount")
    return value


def _round_bps(value: Fraction) -> int:
    numerator = abs(value.numerator) * BASIS_POINTS
    magnitude = (2 * numerator + value.denominator) // (2 * value.denominator)
    if magnitude > MAX_AMOUNT:
        raise SnapshotError("performance_out_of_range")
    return -magnitude if value < 0 else magnitude


def _period(row: Any) -> tuple[date, date, int, int, int]:
    """One period's (start, end, opening, before-flow, external flow) in checked form; any other shape is refused."""
    if not isinstance(row, dict) or set(row) != _FIELDS:
        raise SnapshotError("invalid_performance_period")
    start, end = _date(row["start"]), _date(row["end"])
    opening, before = _amount(row["opening_minor"], 1), _amount(row["before_flow_minor"], 0)
    flow = _amount(row["external_flow_minor"], -MAX_AMOUNT)
    return start, end, opening, before, flow


class _PeriodChain:
    """The running state of a chain of periods: each must start where the last ended, and each opens where the last closed."""

    def __init__(self) -> None:
        self.first: date | None = None
        self.previous: date | None = None
        self.closing = 0
        self.deposited = 0
        self.withdrawn = 0
        self.value_change = 0
        self.ratio = Fraction(1)
        self.peak = Fraction(1)
        self.largest_drop = Fraction(0)
        self.peak_day: date | None = None
        self.drop_high: date | None = None
        self.drop_low: date | None = None

    def add(self, row: Any) -> None:
        start, end, opening, before, flow = _period(row)
        if start >= end or (self.previous is not None and (start != self.previous or opening != self.closing)):
            raise SnapshotError("performance_does_not_reconcile")
        self.first = self.first or start
        self.previous = end
        self.closing = before + flow
        if not 0 <= self.closing <= MAX_AMOUNT:
            raise SnapshotError("invalid_performance_amount")
        self.deposited += max(flow, 0)
        self.withdrawn += max(-flow, 0)
        self.value_change += before - opening
        self.ratio *= Fraction(before, opening)
        self.peak_day = self.peak_day or start
        if self.ratio > self.peak:
            self.peak, self.peak_day = self.ratio, end
        drop = (self.peak - self.ratio) / self.peak
        if drop > self.largest_drop:
            self.largest_drop, self.drop_high, self.drop_low = drop, self.peak_day, end


def time_weighted(value: Any, snapshot: AllocationSnapshot) -> Performance:
    """Compound each period's pre-flow value over its opening; require the full chain to reconcile."""
    if snapshot.reporting_currency is None:
        raise SnapshotError("performance_requires_one_currency")
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_PERIODS:
        raise SnapshotError("invalid_performance_periods")
    chain = _PeriodChain()
    for row in value:
        chain.add(row)
    if chain.first is None or chain.previous != snapshot.priced_on or chain.closing != snapshot.total_minor:
        raise SnapshotError("performance_does_not_reconcile")
    first, ratio, drop_high, drop_low = chain.first, chain.ratio, chain.drop_high, chain.drop_low
    deposited, withdrawn = chain.deposited, chain.withdrawn
    return Performance(
        first.isoformat(),
        snapshot.priced_on.isoformat(),
        snapshot.reporting_currency,
        len(value),
        _round_bps(ratio - 1),
        deposited - withdrawn,
        deposited,
        withdrawn,
        chain.value_change,
        Drawdown(_round_bps(chain.largest_drop), drop_high.isoformat() if drop_high else None, drop_low.isoformat() if drop_low else None),
    )


@dataclass(frozen=True)
class Benchmark:
    """A benchmark: its label and return in basis points."""

    label: str
    return_bps: int
    portfolio_minus_bps: int


def compare_benchmark(raw: Any, history: Performance | None) -> Benchmark:
    """Compare user-supplied total-return levels only over the same dates and currency."""
    fields = {"label", "currency", "start", "end", "opening_level", "closing_level"}
    if history is None or not isinstance(raw, dict) or set(raw) != fields:
        raise SnapshotError("invalid_benchmark")
    if (raw["currency"], raw["start"], raw["end"]) != (history.currency, history.start, history.end):
        raise SnapshotError("unaligned_benchmark")
    label = raw["label"]
    if (
        not isinstance(label, str)
        or not 1 <= len(label) <= MAX_BENCHMARK_LABEL
        or not label.isascii()
        or not all(c.isalnum() or c in " ._-" for c in label)
        or not label.strip()
    ):
        raise SnapshotError("invalid_benchmark")
    opening, closing = _amount(raw["opening_level"], 1), _amount(raw["closing_level"], 0)
    bps = _round_bps(Fraction(closing, opening) - 1)
    return Benchmark(label, bps, history.return_bps - bps)
