"""Read-only material-change coordinator above already authorised typed snapshots.

Deterministic owner-reviewed eligibility, not an AI model or source reader.
The host checks eligibility, reads only the approved scope, checks again,
and persists proposed metadata alongside its durable notification outbox.
No source, network, OS, ActionGateway or model port exists here.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_SOURCES = 8
MAX_RULES = 16
MAX_RECORDS = 128
MAX_SEEN = 512
MAX_AMOUNT = 10**12
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
KINDS = frozenset({"bill", "commitment", "offer"})
TRIGGERS = frozenset({"scheduled", "event"})
QUIET_BOUNDARIES = 2


class MonitorError(ValueError):
    """Invalid or inconsistent reviewed metadata."""


def _identity(value: str) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _integer(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _text(value: str, limit: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


@dataclass(frozen=True)
class Scope:
    """A source and binding that a monitor plan covers."""

    source: str
    binding: str

    def __post_init__(self) -> None:
        if not _identity(self.source) or not _identity(self.binding):
            raise MonitorError("invalid_scope")


@dataclass(frozen=True)
class Rule:
    """A monitoring rule: the identity, topic and kind of change it watches for."""

    identity: str
    topic: str
    kind: str
    priority: int
    horizon_days: int
    currency: str | None = None
    amount_limit: int | None = None

    def __post_init__(self) -> None:
        if not _identity(self.identity) or not _identity(self.topic) or self.kind not in KINDS:
            raise MonitorError("invalid_rule")
        if not _integer(self.priority, 1, 5) or not _integer(self.horizon_days, 0, 90):
            raise MonitorError("invalid_rule")
        if (self.currency is None) != (self.amount_limit is None):
            raise MonitorError("invalid_rule_amount")
        if self.currency is not None and (not _CURRENCY.fullmatch(self.currency) or not _integer(self.amount_limit, 0, MAX_AMOUNT)):
            raise MonitorError("invalid_rule_amount")
        if (self.kind == "bill" and (self.amount_limit is None or self.amount_limit == 0)) or (self.kind == "commitment" and self.amount_limit is not None):
            raise MonitorError("invalid_rule_amount")


@dataclass(frozen=True)
class Plan:
    """A reviewed monitoring plan with its identity, reviewed revision and covered scopes."""

    identity: str
    reviewed_revision: str
    scopes: tuple[Scope, ...]
    rules: tuple[Rule, ...]
    zone: str
    cadence_minutes: int = 60
    daily_budget: int = 8
    max_interruptions: int = 3
    daily_interruptions: int = 5
    triggers: frozenset[str] = frozenset({"scheduled"})
    quiet: tuple[int, int] | None = None
    state: str = "active"
    stop_after: datetime | None = None
    stop_when_resolved: bool = False

    def _check_shape(self) -> None:
        if not _identity(self.identity) or not _identity(self.reviewed_revision):
            raise MonitorError("invalid_plan")
        if not 1 <= len(self.scopes) <= MAX_SOURCES or len({scope.source for scope in self.scopes}) != len(self.scopes):
            raise MonitorError("invalid_plan_scope")
        if not 1 <= len(self.rules) <= MAX_RULES or len({rule.identity for rule in self.rules}) != len(self.rules):
            raise MonitorError("invalid_plan_rule")
        if not self.triggers or not self.triggers <= TRIGGERS or self.state not in {"active", "paused", "stopped"}:
            raise MonitorError("invalid_plan")

    def _check_schedule(self) -> None:
        try:
            ZoneInfo(self.zone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise MonitorError("invalid_zone") from exc
        if not _integer(self.cadence_minutes, 15, 1440) or not _integer(self.daily_budget, 1, 24):
            raise MonitorError("invalid_cadence")

    def _check_limits(self) -> None:
        if not _integer(self.max_interruptions, 1, 5) or not _integer(self.daily_interruptions, 1, 8):
            raise MonitorError("invalid_interruptions")
        if self.quiet is not None and (
            len(self.quiet) != QUIET_BOUNDARIES or self.quiet[0] == self.quiet[1] or not all(_integer(v, 0, 1439) for v in self.quiet)
        ):
            raise MonitorError("invalid_quiet")
        if self.stop_after is not None and not _aware(self.stop_after):
            raise MonitorError("invalid_end")

    def __post_init__(self) -> None:
        self._check_shape()
        self._check_schedule()
        self._check_limits()


@dataclass(frozen=True)
class Evidence:
    """A reference to one source item: its source, its id and its version digest."""

    source: str
    source_id: str
    version_sha256: str
    locator: str
    dated: date

    def __post_init__(self) -> None:
        if (
            not _identity(self.source)
            or not _identity(self.source_id)
            or not _HASH.fullmatch(self.version_sha256)
            or not _text(self.locator, 180)
            or type(self.dated) is not date
        ):
            raise MonitorError("invalid_evidence")


@dataclass(frozen=True)
class Candidate:
    """A candidate change found for a rule, with its identity, topic and title."""

    identity: str
    topic: str
    title: str
    kind: str
    evidence: Evidence
    open: bool
    deadline: date | None = None
    currency: str | None = None
    amount: int | None = None
    previous_amount: int | None = None
    previous_evidence: Evidence | None = None

    def _check_identity(self) -> None:
        if not _identity(self.identity) or not _identity(self.topic) or self.kind not in KINDS or not _text(self.title, 180) or type(self.open) is not bool:
            raise MonitorError("invalid_candidate")
        if self.deadline is not None and type(self.deadline) is not date:
            raise MonitorError("invalid_deadline")

    def _check_amounts(self) -> None:
        if (self.currency is None) != (self.amount is None):
            raise MonitorError("invalid_candidate_amount")
        if self.currency is not None and (not _CURRENCY.fullmatch(self.currency) or not _integer(self.amount, 0, MAX_AMOUNT)):
            raise MonitorError("invalid_candidate_amount")

    def _check_previous(self) -> None:
        if (self.previous_amount is None) != (self.previous_evidence is None):
            raise MonitorError("invalid_previous")
        if self.previous_amount is not None and (self.amount is None or not _integer(self.previous_amount, 0, MAX_AMOUNT)):
            raise MonitorError("invalid_previous")

    def __post_init__(self) -> None:
        self._check_identity()
        self._check_amounts()
        self._check_previous()


@dataclass(frozen=True)
class Snapshot:
    """The result of reading one scope, with the read time and whether the read was complete."""

    scope: Scope
    read_at: datetime
    complete: bool
    records: tuple[Candidate, ...]

    def __post_init__(self) -> None:
        if not _aware(self.read_at) or type(self.complete) is not bool or len(self.records) > MAX_RECORDS:
            raise MonitorError("invalid_snapshot")
        if len({item.identity for item in self.records}) != len(self.records):
            raise MonitorError("duplicate_records")
        for item in self.records:
            if item.evidence.source != self.scope.source or (item.previous_evidence is not None and item.previous_evidence.source != self.scope.source):
                raise MonitorError("evidence_outside_scope")


@dataclass(frozen=True)
class State:
    """Persist only bounded one-way digests, timestamps, counters and stop state."""

    plan_id: str
    last_poll: datetime | None = None
    day: date | None = None
    runs: int = 0
    signals_today: int = 0
    seen: tuple[str, ...] = ()
    resolved: bool = False

    def _check_counts(self) -> None:
        if not _identity(self.plan_id) or not _integer(self.runs, 0, 24) or type(self.resolved) is not bool or not _integer(self.signals_today, 0, 8):
            raise MonitorError("invalid_state")

    def _check_days(self) -> None:
        if self.last_poll is not None and not _aware(self.last_poll):
            raise MonitorError("invalid_state")
        if (self.day is not None and type(self.day) is not date) or (self.day is None and (self.runs or self.signals_today)):
            raise MonitorError("invalid_state")

    def _check_seen(self) -> None:
        if len(self.seen) > MAX_SEEN or len(set(self.seen)) != len(self.seen) or not all(_HASH.fullmatch(value) for value in self.seen):
            raise MonitorError("invalid_state")

    def __post_init__(self) -> None:
        self._check_counts()
        self._check_days()
        self._check_seen()

    def serialise(self) -> dict[str, object]:
        """Return the monitor state as a plain dictionary for storage."""
        return {
            "plan_id": self.plan_id,
            "last_poll": self.last_poll.isoformat() if self.last_poll else None,
            "day": self.day.isoformat() if self.day else None,
            "runs": self.runs,
            "signals_today": self.signals_today,
            "seen": list(self.seen),
            "resolved": self.resolved,
        }

    @staticmethod
    def _check_restored_scalars(identity: object, runs: object, signals_today: object, resolved: object) -> None:
        if not isinstance(identity, str) or type(runs) is not int or type(signals_today) is not int or type(resolved) is not bool:
            raise MonitorError("invalid_state")

    @staticmethod
    def _check_restored_collections(last: object, day: object, seen: object) -> None:
        if (last is not None and not isinstance(last, str)) or (day is not None and not isinstance(day, str)):
            raise MonitorError("invalid_state")
        if not isinstance(seen, list) or not all(isinstance(value, str) for value in seen):
            raise MonitorError("invalid_state")

    @classmethod
    def restore(cls, raw: Mapping[str, Any]) -> State:
        """Rebuild a monitor state from a stored dictionary, rejecting unexpected or missing keys."""
        keys = ("plan_id", "last_poll", "day", "runs", "signals_today", "seen", "resolved")
        if set(raw) != set(keys):
            raise MonitorError("invalid_state")
        identity, last, day, runs, signals_today, seen, resolved = (raw[key] for key in keys)
        cls._check_restored_scalars(identity, runs, signals_today, resolved)
        cls._check_restored_collections(last, day, seen)
        try:
            return cls(
                identity, datetime.fromisoformat(last) if last else None, date.fromisoformat(day) if day else None, runs, signals_today, tuple(seen), resolved
            )
        except (ValueError, OverflowError) as exc:
            raise MonitorError("invalid_state") from exc


@dataclass(frozen=True)
class Eligibility:
    """Whether a monitor may run now and, if not, when it may next run."""

    status: str
    next_at: datetime | None = None


def _quiet(plan: Plan, now: datetime) -> bool:
    if plan.quiet is None:
        return False
    local = now.astimezone(ZoneInfo(plan.zone))
    minute = local.hour * 60 + local.minute
    start, end = plan.quiet
    return start <= minute < end if start < end else minute >= start or minute < end


def _next_outside_quiet(plan: Plan, now: datetime) -> datetime:
    # Step along actual UTC minutes through DST transitions.
    candidate = now.astimezone(UTC).replace(second=0, microsecond=0)
    for _minute in range(1501):
        if not _quiet(plan, candidate):
            return max(now, candidate)
        candidate += timedelta(minutes=1)
    raise MonitorError("quiet_window_unavailable")


def _current(plan: Plan, allowed: Mapping[str, str]) -> bool:
    return all(allowed.get(scope.source) == scope.binding for scope in plan.scopes)


def _schedule(plan: Plan, state: State, now: datetime) -> Eligibility:
    local = now.astimezone(ZoneInfo(plan.zone))
    if state.day == local.date() and (state.runs >= plan.daily_budget or state.signals_today >= plan.daily_interruptions):
        next_day = now.astimezone(UTC).replace(second=0, microsecond=0)
        while next_day.astimezone(ZoneInfo(plan.zone)).date() == local.date():
            next_day += timedelta(minutes=1)
        reason = "budget" if state.runs >= plan.daily_budget else "interrupt_budget"
        return Eligibility(reason, _next_outside_quiet(plan, next_day))
    if state.last_poll is not None and now < state.last_poll + timedelta(minutes=plan.cadence_minutes):
        return Eligibility("cadence", _next_outside_quiet(plan, state.last_poll + timedelta(minutes=plan.cadence_minutes)))
    if _quiet(plan, now):
        return Eligibility("quiet", _next_outside_quiet(plan, now))
    return Eligibility("due")


def _hold(plan: Plan, state: State, allowed: Mapping[str, str], now: datetime, online: bool, trigger: str) -> str | None:
    checks = (
        (state.last_poll is not None and state.last_poll > now, "clock_changed"),
        (plan.state != "active", plan.state),
        (state.resolved, "resolved"),
        (plan.stop_after is not None and now >= plan.stop_after, "expired"),
        (not _current(plan, allowed), "scope_changed"),
        (not online, "offline"),
        (trigger not in plan.triggers, "trigger_not_granted"),
        (len(state.seen) >= MAX_SEEN, "history_full"),
    )
    return next((reason for blocked, reason in checks if blocked), None)


def eligible(plan: Plan, state: State, allowed: Mapping[str, str], now: datetime, *, online: bool, trigger: str) -> Eligibility:
    """Call before reading. Replaced/missing permission holds the plan before any read."""
    if not _aware(now) or state.plan_id != plan.identity:
        raise MonitorError("invalid_context")
    hold = _hold(plan, state, allowed, now, online, trigger)
    if hold:
        return Eligibility(hold)
    result = _schedule(plan, state, now)
    if result.next_at is not None and plan.stop_after is not None and result.next_at >= plan.stop_after:
        return Eligibility("expiry_before_next")
    return result


@dataclass(frozen=True)
class Signal:
    """A detected change: its marker, the rule that matched and its priority."""

    marker: str
    rule: str
    priority: int
    source: str
    title: str
    reason: str
    next_step: str
    evidence: tuple[Evidence, ...]
    deadline: date | None


@dataclass(frozen=True)
class Outcome:
    """The result of a monitor run: its status, the new state and the signals raised."""

    status: str
    state: State
    signals: tuple[Signal, ...] = ()
    coverage: tuple[tuple[str, str], ...] = ()
    deferred: int = 0
    next_at: datetime | None = None


def _marker(rule: Rule, scope: Scope, item: Candidate) -> str:
    payload = (
        rule.identity,
        scope.source,
        scope.binding,
        item.identity,
        item.topic,
        item.kind,
        item.deadline.isoformat() if item.deadline else None,
        item.currency,
        item.amount,
        item.previous_amount,
    )
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _bill(rule: Rule, item: Candidate) -> tuple[str, str] | None:
    if item.currency != rule.currency or item.amount is None or item.previous_amount is None or item.previous_evidence is None or rule.amount_limit is None:
        return None
    if item.previous_evidence.dated > item.evidence.dated:
        return None
    change = item.amount - item.previous_amount
    if abs(change) < rule.amount_limit:
        return None
    return (
        f"Reported bill changed by {change} {rule.currency} minor units, meeting your {rule.amount_limit}-unit review threshold.",
        "Review both dated bill records and confirm what changed before deciding whether anything is due.",
    )


def _commitment(rule: Rule, item: Candidate, today: date) -> tuple[str, str] | None:
    if item.deadline is None or (item.deadline - today).days > rule.horizon_days:
        return None
    when = f"{(today - item.deadline).days} days overdue" if item.deadline < today else f"due {item.deadline.isoformat()}"
    return (
        f"Reported open commitment is {when}, within your reviewed reminder rule.",
        "Open the source and verify the deadline; prepare a next step, not an external action.",
    )


def _offer(rule: Rule, item: Candidate, today: date) -> tuple[str, str] | None:
    if item.deadline is None or not today <= item.deadline <= today + timedelta(days=rule.horizon_days):
        return None
    if (today - item.evidence.dated).days > rule.horizon_days:
        return None
    if rule.amount_limit is not None:
        if item.currency != rule.currency or item.amount is None or item.amount > rule.amount_limit:
            return None
        detail = f"Reported total {item.amount} {rule.currency} minor units is within your reviewed {rule.amount_limit}-unit budget."
    else:
        detail = "Reported opportunity matches your reviewed topic; no price claim."
    return (
        f"{detail} Deadline {item.deadline.isoformat()}; availability and terms unverified.",
        "Review the dated source, eligibility and current terms before any commitment.",
    )


def _signal(rule: Rule, scope: Scope, item: Candidate, today: date) -> Signal | None:
    if not item.open or item.kind != rule.kind or item.topic != rule.topic or item.evidence.dated > today:
        return None
    words = _bill(rule, item) if item.kind == "bill" else _commitment(rule, item, today) if item.kind == "commitment" else _offer(rule, item, today)
    if words is None:
        return None
    refs = (item.evidence,) if item.previous_evidence is None or item.kind != "bill" else (item.evidence, item.previous_evidence)
    reason = f"{words[0]} Source dated {item.evidence.dated.isoformat()}; figures as reported, not verified."
    return Signal(_marker(rule, scope, item), rule.identity, rule.priority, scope.source, item.title, reason, words[1], refs, item.deadline)


def _snapshots(plan: Plan, supplied: tuple[Snapshot, ...], now: datetime) -> tuple[dict[str, Snapshot], tuple[tuple[str, str], ...]]:
    approved = {scope.source: scope for scope in plan.scopes}
    checked: dict[str, Snapshot] = {}
    for snap in supplied:
        if snap.scope.source in checked or approved.get(snap.scope.source) != snap.scope:
            raise MonitorError("snapshot_outside_scope")
        if snap.read_at > now or now - snap.read_at > timedelta(minutes=plan.cadence_minutes):
            raise MonitorError("stale_snapshot")
        checked[snap.scope.source] = snap
    coverage = tuple((source, "missing" if source not in checked else "complete" if checked[source].complete else "partial") for source in approved)
    return checked, coverage


def _resolved(plan: Plan, checked: dict[str, Snapshot], complete: bool) -> bool:
    if not plan.stop_when_resolved or not complete:
        return False
    for rule in plan.rules:
        matches = [item for snap in checked.values() for item in snap.records if item.topic == rule.topic and item.kind == rule.kind]
        if not matches or any(item.open for item in matches):
            return False
    return True


def _signals(plan: Plan, checked: dict[str, Snapshot], state: State, today: date) -> list[Signal]:
    found = {}
    for snap in checked.values():
        for item in snap.records:
            for rule in plan.rules:
                signal = _signal(rule, snap.scope, item, today)
                if signal is not None and signal.marker not in state.seen:
                    found[signal.marker] = signal
    return sorted(found.values(), key=lambda s: (-s.priority, s.deadline or date.max, s.marker))


def evaluate(
    plan: Plan,
    state: State,
    allowed: Mapping[str, str],
    now: datetime,
    supplied: tuple[Snapshot, ...],
    *,
    online: bool,
    trigger: str,
) -> Outcome:
    """Proposed durable transition only; atomically save state and signal outbox together."""
    gate = eligible(plan, state, allowed, now, online=online, trigger=trigger)
    if gate.status != "due":
        if supplied:
            raise MonitorError("snapshot_not_due")
        return Outcome(gate.status, state, next_at=gate.next_at)
    checked, coverage = _snapshots(plan, supplied, now)
    today = now.astimezone(ZoneInfo(plan.zone)).date()
    complete = all(status == "complete" for _, status in coverage)
    found = _signals(plan, checked, state, today)
    already = state.signals_today if state.day == today else 0
    current = found[: min(plan.max_interruptions, plan.daily_interruptions - already, MAX_SEEN - len(state.seen))]
    next_state = replace(
        state,
        last_poll=now,
        day=today,
        runs=(state.runs if state.day == today else 0) + 1,
        signals_today=already + len(current),
        seen=state.seen + tuple(signal.marker for signal in current),
        resolved=_resolved(plan, checked, complete),
    )
    following = eligible(plan, next_state, allowed, now, online=online, trigger=trigger)
    status = "resolved" if next_state.resolved else "material" if current else "no_material" if complete else "incomplete"
    return Outcome(status, next_state, tuple(current), coverage, len(found) - len(current), following.next_at)
