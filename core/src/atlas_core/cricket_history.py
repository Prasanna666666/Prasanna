"""Deterministic historical men's Test queries over curated, explicitly bounded head-to-head evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit

_MATCH = re.compile(r"When did (?P<winner>[A-Za-z ]+?) last beat (?P<opponent>[A-Za-z ]+?) in a (?:men's )?Test(?: match)?\??", re.IGNORECASE)
_ALIASES = {
    "australia": "AUS",
    "aus": "AUS",
    "new zealand": "NZ",
    "nz": "NZ",
    "india": "IND",
    "ind": "IND",
    "england": "ENG",
    "eng": "ENG",
}


def _team(value: str) -> str | None:
    return _ALIASES.get(" ".join(value.casefold().split()))


def _https(url: str) -> bool:
    try:
        split = urlsplit(url)
        return split.scheme == "https" and bool(split.hostname) and split.username is None and split.password is None
    except ValueError:
        return False


@dataclass(frozen=True)
class TestWin:
    winner: str
    opponent: str
    completed: date
    venue: str
    margin: str
    source: str


@dataclass(frozen=True)
class SeriesEvidence:
    """Snapshot of completed men's Test wins in both directions for one pair.

    The coverage source proves the pair's record through the cutoff. The match source is evidence for one specific result.
    """

    teams: frozenset[str]
    covered_from: date
    covered_through: date
    coverage_source: str
    wins: tuple[TestWin, ...]
    covered_winners: frozenset[str] | None = None  # defaults to both directions


@dataclass(frozen=True)
class LastTestWin:
    requested_as_of: date
    covered_from: date
    covered_through: date
    coverage_source: str
    match: TestWin | None

    @property
    def stale(self) -> bool:
        return self.covered_through < self.requested_as_of


def last_test_win(question: str, as_of: date, evidence: SeriesEvidence) -> LastTestWin | None:
    """None means unsupported question or unavailable evidence, never that a team has never won."""
    parsed = _MATCH.fullmatch(question.strip())
    if not parsed:
        return None
    winner, opponent = _team(parsed["winner"]), _team(parsed["opponent"])
    if winner is None or opponent is None or winner == opponent or frozenset({winner, opponent}) != evidence.teams:
        return None
    if winner not in (evidence.teams if evidence.covered_winners is None else evidence.covered_winners):
        return None
    if evidence.covered_through < evidence.covered_from or as_of < evidence.covered_from or not _https(evidence.coverage_source):
        return None
    seen: set[date] = set()
    for row in evidence.wins:
        if (
            row.winner == row.opponent
            or frozenset({row.winner, row.opponent}) != evidence.teams
            or not evidence.covered_from <= row.completed <= evidence.covered_through
            or row.completed in seen
            or not (row.venue.strip() and row.margin.strip() and _https(row.source))
        ):
            return None
        seen.add(row.completed)
    cutoff = min(as_of, evidence.covered_through)
    wins = [row for row in evidence.wins if row.winner == winner and row.completed <= cutoff]
    latest = max(wins, key=lambda row: row.completed, default=None)
    return LastTestWin(as_of, evidence.covered_from, cutoff, evidence.coverage_source, latest)
