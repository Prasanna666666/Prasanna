"""UC-056 local what-if arithmetic: evidence-backed values and explicit owner assumptions.

There are no provider calls, writes, inferred missing values, or model instructions here.
The caller supplies only currently permitted, version-checked evidence. Cost is in minor units;
time is in hundredths of an hour. Every interval remains an interval after scaling and addition.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Metric = Literal["upfront", "monthly", "time"]
Priority = Literal["cost", "time"]
MAX_QUANTITY = 999_999_999
MAX_MONTHS = 120
MAX_TITLE = 120
MAX_NAME = 80
MIN_OPTIONS = 2
MAX_OPTIONS = 3
CURRENCIES = frozenset({"EUR", "USD", "GBP", "INR", "CAD", "AUD", "CHF", "DKK", "NOK", "SEK", "SGD"})


@dataclass(frozen=True)
class Interval:
    """Inclusive bounds, with no implied probability or midpoint."""

    low: int
    high: int

    def __post_init__(self) -> None:
        if type(self.low) is not int or type(self.high) is not int or not 0 <= self.low <= self.high:
            raise ValueError("Invalid nonnegative interval")

    def __add__(self, other: Interval) -> Interval:
        return Interval(self.low + other.low, self.high + other.high)

    def scale(self, months: int) -> Interval:
        """Scale the interval by a number of months."""
        return Interval(self.low * months, self.high * months)


@dataclass(frozen=True)
class Evidence:
    """An amount from a permitted evidence record, never accepted directly from an edit form.

    A task/citation locator is meaningful only after the host has checked its current scope
    and version. The host must build this catalogue afresh for every request.
    """

    ref: str
    label: str
    metric: Metric
    interval: Interval
    currency: str | None
    as_of: str
    task_id: str
    citation_index: int


@dataclass(frozen=True)
class Assumption:
    """One assumption in a decision: its interval and the evidence behind it."""

    interval: Interval | None = None
    evidence: Evidence | None = None

    def __post_init__(self) -> None:
        if self.evidence is not None and self.interval != self.evidence.interval:
            raise ValueError("Evidence and amount disagree")
        if self.interval is not None and self.interval.high > MAX_QUANTITY:
            raise ValueError("Amount exceeds workspace limit")


@dataclass(frozen=True)
class Option:
    """One option in a decision: its name and its upfront cost assumption."""

    name: str
    upfront: Assumption
    monthly: Assumption
    time: Assumption


@dataclass(frozen=True)
class Choice:
    """The choice being made: its title, the months it covers and its options."""

    title: str
    months: int
    currency: str
    priority: Priority
    options: tuple[Option, ...]

    def __post_init__(self) -> None:
        if not self.title.strip() or len(self.title) > MAX_TITLE or type(self.months) is not int or not 1 <= self.months <= MAX_MONTHS:
            raise ValueError("Enter a title and a horizon from 1 to 120 months")
        if self.currency not in CURRENCIES or self.priority not in ("cost", "time"):
            raise ValueError("Select a supported currency and priority")
        if not MIN_OPTIONS <= len(self.options) <= MAX_OPTIONS:
            raise ValueError("Compare two or three named options")
        names = [option.name.strip().casefold() for option in self.options]
        if len(set(names)) != len(names) or any(not name or len(name) > MAX_NAME for name in names):
            raise ValueError("Give each option a distinct name")
        for option in self.options:
            _check_evidence(option, self.currency)


def _check_evidence(option: Option, currency: str) -> None:
    for field in ("upfront", "monthly", "time"):
        evidence = getattr(option, field).evidence
        if evidence is not None and (evidence.metric != field or evidence.currency != (None if field == "time" else currency)):
            raise ValueError("Evidence does not match the amount's unit")


@dataclass(frozen=True)
class Outcome:
    """Result of one option: its total cost interval for the choice."""

    option: Option
    total_cost: Interval | None
    total_time: Interval | None


def _total(option: Option, months: int) -> Interval | None:
    upfront, monthly = option.upfront.interval, option.monthly.interval
    if upfront is None or monthly is None:
        return None
    return upfront + monthly.scale(months)


def outcomes(choice: Choice) -> tuple[Outcome, ...]:
    """One-off plus monthly times horizon; unknown never means zero."""
    return tuple(
        Outcome(option, _total(option, choice.months), option.time.interval.scale(choice.months) if option.time.interval is not None else None)
        for option in choice.options
    )


@dataclass(frozen=True)
class Recommendation:
    """Recommended option for a decision, with the reason it was chosen."""

    winner: str | None
    reason: str


def _measure(outcome: Outcome, priority: Priority) -> Interval | None:
    return outcome.total_cost if priority == "cost" else outcome.total_time


def recommend(choice: Choice, results: tuple[Outcome, ...]) -> Recommendation:
    """A clear winner must be strictly better at every bound, based on the stated priority.

    Even a lower midpoint is not a win when ranges overlap. The other metric is a trade-off,
    not an unstated weight. No purchase/commitment is implied.
    """
    criterion = "total cost" if choice.priority == "cost" else "total time"
    measures = [_measure(outcome, choice.priority) for outcome in results]
    if any(value is None for value in measures):
        return Recommendation(None, f"No recommendation: {criterion} is unknown for at least one option.")
    known = [(outcome, value) for outcome, value in zip(results, measures, strict=True) if value is not None]
    for outcome, value in known:
        if all(value.high < other.low for candidate, other in known if candidate is not outcome):
            return Recommendation(
                outcome.option.name, f"Lowest {criterion} across the stated ranges; your selected priority. Review the other trade-off before deciding."
            )
    return Recommendation(None, f"No clear winner on {criterion}: the amounts are equal or their stated ranges overlap.")
