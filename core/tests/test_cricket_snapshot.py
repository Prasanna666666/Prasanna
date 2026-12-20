"""Frozen cricket series snapshot (atlas_core.cricket_snapshot)."""

from datetime import date

from atlas_core.cricket_snapshot import historical_cricket


def test_a_question_about_the_last_covered_win_returns_the_sourced_match():
    result = historical_cricket("When did New Zealand last beat Australia in a Test?", date(2026, 12, 20))
    answer = result["answer"]
    assert answer is not None
    assert answer["match"]["winner"] == "NZ"
    assert answer["match"]["opponent"] == "AUS"
    assert answer["match"]["completed"] == "2011-12-12"
    assert answer["coverage_source"].startswith("https://")


def test_a_question_outside_the_frozen_slice_returns_no_answer():
    assert historical_cricket("Who won the 1983 World Cup?", date(2026, 12, 20)) == {"answer": None}
