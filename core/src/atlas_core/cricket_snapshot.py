"""One sourced, explicitly frozen series-history slice; not a live feed."""

from datetime import date
from typing import Any

from .cricket_history import SeriesEvidence, TestWin, last_test_win

_SNAPSHOT = SeriesEvidence(
    teams=frozenset({"NZ", "AUS"}),
    covered_from=date(2011, 12, 1),
    covered_through=date(2026, 12, 8),
    coverage_source="https://www.cricket.com.au/news/4620054/new-zealand-test-series-in-australia-perth-stadium-four-kyle-jamieson-tom-latham-rachin-ravindra-glenn-phillips-will-orourke-tom-blundell-daryl-mitchell-every-player-preview-kiwis",
    wins=(TestWin("NZ", "AUS", date(2011, 12, 12), "Bellerive Oval, Hobart", "7 runs", "https://archive.nzc.nz/Scorecards/346/346454.html"),),
    covered_winners=frozenset({"NZ"}),
)


def historical_cricket(question: str, as_of: date) -> dict[str, Any]:
    result = last_test_win(question, as_of, _SNAPSHOT)
    if result is None:
        return {"answer": None}
    match = result.match
    return {
        "answer": {
            "covered_from": result.covered_from.isoformat(),
            "covered_through": result.covered_through.isoformat(),
            "coverage_source": result.coverage_source,
            "stale": result.stale,
            "match": {
                "winner": match.winner,
                "opponent": match.opponent,
                "completed": match.completed.isoformat(),
                "venue": match.venue,
                "margin": match.margin,
                "source": match.source,
            }
            if match
            else None,
        },
    }
