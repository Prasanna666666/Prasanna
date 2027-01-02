"""UC-057: compare already-authorised, bounded evidence snapshots without scanning or inferring causality.

The caller supplies current permission-checked observations, never a library path.
Only an adapter's explicit logical event identity and verified correlation key can
join observations. Titles, proximity and similar amounts never establish a link.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date

from .rules import load_rules

DOMAIN_LABELS = dict(load_rules().raw["life_rewind_domains"])
DOMAINS = tuple(DOMAIN_LABELS)
STATES = ("complete", "partial", "unavailable", "not_allowed")
MAX_OBSERVATIONS = 2000
MAX_EVENTS = 200
MAX_TEXT = 1000


@dataclass(frozen=True)
class EvidenceRef:
    """An opaque, versioned reference from the authorised adapter, never a URL/path to follow."""

    domain: str
    source_id: str
    version: str
    locator: str
    kind: str = "original"  # record_view is a current signed record projection, not an original file

    @property
    def key(self) -> str:
        """Return a stable key that identifies the evidence reference."""
        return hashlib.sha256(json.dumps([self.domain, self.source_id, self.version, self.locator, self.kind]).encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    """An observation from a source: its evidence reference and event identity."""

    evidence: EvidenceRef
    event_id: str  # stable logical identity within this original source
    title: str
    day: date | None  # actual event date, not modified/import date
    revision: int = 0  # explicit adapter sequence for this logical event
    correlation: str | None = None  # verified shared event identity, not a guessed correlation


@dataclass(frozen=True)
class Snapshot:
    """Snapshot of a domain at a point in time: the domain, its state and its values."""

    domain: str
    state: str
    observations: tuple[Observation, ...] = ()
    notice: str = ""  # explicit adapter coverage/limitations, never guessed history


@dataclass(frozen=True)
class Interval:
    """A closed range of calendar days with a start and an end."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("Choose an end date on or after the start.")

    def contains(self, day: date) -> bool:
        """Report whether a day falls inside the interval."""
        return self.start <= day <= self.end


@dataclass(frozen=True)
class Event:
    """A change event in a domain: its current and earlier observations."""

    current: tuple[Observation, ...]
    earlier: tuple[Observation, ...]
    day: date | None
    status: str
    dates: tuple[date, ...]

    @property
    def domains(self) -> tuple[str, ...]:
        """Return the sorted domains covered by the current observations of an event."""
        return tuple(sorted({o.evidence.domain for o in self.current}))


@dataclass(frozen=True)
class Comparison:
    """A comparison between two intervals of days."""

    first: Interval
    second: Interval
    coverage: tuple[tuple[str, str], ...]
    first_events: tuple[Event, ...]
    second_events: tuple[Event, ...]
    unresolved: tuple[Event, ...]
    first_total: int
    second_total: int
    unresolved_total: int
    filtered_domains: tuple[str, ...]
    through: date | None
    coverage_notes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class OriginalEvidence:
    """Evidence for an original source: its reference and title."""

    ref: EvidenceRef
    title: str
    excerpt: str


def _validate(obs: Observation, domain: str) -> None:
    if obs.evidence.domain != domain or not obs.event_id or not obs.evidence.source_id or not obs.evidence.version:
        raise ValueError("Snapshot evidence identity is missing or does not match its domain.")
    if obs.evidence.kind not in ("original", "record_view"):
        raise ValueError("The evidence kind is not supported.")
    strings = (obs.event_id, obs.title, obs.evidence.source_id, obs.evidence.version, obs.evidence.locator, obs.correlation or "")
    if any(len(s) > MAX_TEXT for s in strings) or obs.revision < 0:
        raise ValueError("Snapshot evidence is outside the bounded timeline format.")


def _observations(
    snapshots: Iterable[Snapshot], domains: tuple[str, ...]
) -> tuple[list[Observation], tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    """Do not show observations from any omitted, unavailable or ungranted source."""
    selected: dict[str, Snapshot] = {}
    for snap in snapshots:
        if snap.domain in domains:
            if snap.domain in selected or snap.state not in STATES or len(snap.notice) > MAX_TEXT:
                raise ValueError("Each selected source needs one valid coverage status.")
            selected[snap.domain] = snap
    observations: list[Observation] = []
    coverage, notes = [], []
    for domain in domains:
        selected_snap = selected.get(domain)
        state = selected_snap.state if selected_snap else "unavailable"
        coverage.append((domain, state))
        if selected_snap is not None and selected_snap.notice:
            notes.append((domain, selected_snap.notice))
        if selected_snap is None or state not in ("complete", "partial"):
            continue
        if len(observations) + len(selected_snap.observations) > MAX_OBSERVATIONS:
            raise ValueError("The selected snapshot exceeds the timeline limit; narrow the authorised selection.")
        for obs in selected_snap.observations:
            _validate(obs, domain)
            observations.append(obs)
    return observations, tuple(coverage), tuple(notes)


def _logical_key(obs: Observation) -> tuple[str, ...]:
    return obs.evidence.domain, obs.evidence.source_id, obs.event_id


def _sequence(obs: Observation) -> tuple[str, ...]:
    return (*_logical_key(obs), str(obs.revision), obs.evidence.version, obs.evidence.locator, obs.title, str(obs.day), obs.correlation or "")


def _event(current: list[Observation], earlier: list[Observation]) -> Event:
    current.sort(key=_sequence)
    earlier.sort(key=_sequence)
    dates = tuple(sorted({o.day for o in current if o.day is not None}))
    revisions: dict[tuple[str, ...], set[tuple[date | None, str | None]]] = defaultdict(set)
    for obs in current:
        revisions[_logical_key(obs)].add((obs.day, obs.correlation))
    conflict = any(len(values) > 1 for values in revisions.values()) or len(dates) > 1
    if conflict:
        return Event(tuple(current), tuple(earlier), None, "conflict", dates)
    if not dates:
        return Event(tuple(current), tuple(earlier), None, "unknown", dates)
    status = "some_dates_unknown" if any(o.day is None for o in current) else "dated"
    return Event(tuple(current), tuple(earlier), dates[0], status, dates)


def _events(observations: list[Observation]) -> list[Event]:
    """A later revision corrects the same event, even if its date moved. It is not a second event."""
    versions: dict[tuple[str, ...], set[Observation]] = defaultdict(set)
    for obs in observations:
        versions[_logical_key(obs)].add(obs)
    groups: dict[tuple[str, ...], tuple[list[Observation], list[Observation]]] = {}
    for logical, rows in versions.items():
        revision = max(o.revision for o in rows)
        latest = [o for o in rows if o.revision == revision]
        tokens = {o.correlation for o in latest}
        token = next(iter(tokens)) if len(tokens) == 1 else None
        # A supplied correlation key is allowed only when the latest revisions agree.
        key = ("verified", token) if token is not None else ("unlinked", *logical)
        current, earlier = groups.setdefault(key, ([], []))
        current.extend(latest)
        earlier.extend(o for o in rows if o.revision < revision)
    return sorted((_event(c, e) for c, e in groups.values()), key=lambda e: (e.day or date.max, _sequence(e.current[0])))


def _check_periods(first: Interval, second: Interval, domains: tuple[str, ...], through: date | None) -> None:
    """Refuse overlapping periods, an empty or unsupported source list, and a timeline focus outside both periods."""
    if first.end >= second.start and second.end >= first.start:
        raise ValueError("Choose two non-overlapping periods so the same event is never counted twice.")
    if not domains or len(set(domains)) != len(domains) or set(domains) - set(DOMAINS):
        raise ValueError("Choose at least one supported source.")
    if through is not None and not min(first.start, second.start) <= through <= max(first.end, second.end):
        raise ValueError("Choose a timeline focus within the comparison.")


def _moved_out_notes(events: list[Event], first: Interval, second: Interval, notes: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
    """A note for corrections that moved an event out of both periods: not a second event, but never silently dropped."""
    # A correction that moves an event out of a period is not a second event, but it must not vanish silently.
    moved_out = [
        e
        for e in events
        if e.day is not None
        and not first.contains(e.day)
        and not second.contains(e.day)
        and any(o.day is not None and (first.contains(o.day) or second.contains(o.day)) for o in e.earlier)
    ]
    if not moved_out:
        return notes
    return (
        *notes,
        (
            "corrections",
            f"{len(moved_out)} corrected event(s) now dated outside both periods: shown as corrections of the same event, not counted as separate events.",
        ),
    )


def _shown(events: list[Event], through: date | None) -> tuple[Event, ...]:
    """The events on the displayed timeline up to the focus date, capped at the display limit."""
    return tuple(e for e in events if through is None or (e.day is not None and e.day <= through))[:MAX_EVENTS]


def compare(snapshots: Iterable[Snapshot], first: Interval, second: Interval, *, domains: tuple[str, ...] = DOMAINS, through: date | None = None) -> Comparison:
    """Compare disjoint inclusive periods. A scrub date filters the displayed timeline only, not the counts."""
    _check_periods(first, second, domains, through)
    observations, coverage, notes = _observations(snapshots, domains)
    events = _events(observations)
    a = [e for e in events if e.day is not None and first.contains(e.day)]
    b = [e for e in events if e.day is not None and second.contains(e.day)]
    unresolved = [e for e in events if e.day is None]
    notes = _moved_out_notes(events, first, second, notes)
    shown_a = _shown(a, through)
    shown_b = _shown(b, through)
    return Comparison(first, second, coverage, shown_a, shown_b, tuple(unresolved[:MAX_EVENTS]), len(a), len(b), len(unresolved), domains, through, notes)


def open_original(snapshots: Iterable[Snapshot], key: str, reader: Callable[[EvidenceRef], OriginalEvidence | None]) -> OriginalEvidence | None:
    """Re-check the currently permitted snapshot before asking the signed source reader.

    The caller must enforce the grant at the actual original read and return the
    exact observed id/version/locator. A mismatching or unavailable read is not
    replaced by a cached excerpt.
    """
    observations, _, _ = _observations(snapshots, DOMAINS)
    ref = next((o.evidence for o in observations if o.evidence.key == key), None)
    if ref is None:
        return None
    original = reader(ref)
    return original if original is not None and original.ref == ref else None
