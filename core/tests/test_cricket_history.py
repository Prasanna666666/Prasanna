"""Offline-only golden case. The controls are synthetic and are not Atlas production data."""

from dataclasses import replace
from datetime import date

from atlas_core.cricket_history import SeriesEvidence, last_test_win
from atlas_core.cricket_history import TestWin as Win

QUESTION = "When did New Zealand last beat Australia in a Test?"
START, CUTOFF = date(2011, 12, 1), date(2026, 12, 8)
HOBART = Win("NZ", "AUS", date(2011, 12, 12), "Hobart", "7 runs", "https://archive.nzc.nz/Scorecards/346/346454.html")
REVERSE = Win("AUS", "NZ", date(2025, 1, 1), "Synthetic venue", "2 wickets", "https://example.org/synthetic")
RECORD = SeriesEvidence(frozenset({"NZ", "AUS"}), START, CUTOFF, "https://example.org/synthetic-coverage", (REVERSE, HOBART))


def test_last_test_win_uses_completion_and_winner_direction():
    for question in (QUESTION, "When did NZ last beat AUS in a men's Test match?"):
        result = last_test_win(question, CUTOFF, RECORD)
        assert result is not None
        assert result.match == HOBART
        assert result.coverage_source == RECORD.coverage_source
        assert not result.stale
    before_hobart = last_test_win(QUESTION, START, RECORD)
    assert before_hobart is not None and before_hobart.match is None
    assert before_hobart.covered_from == before_hobart.covered_through == START


def test_stale_snapshot_reports_its_actual_cutoff_and_does_not_claim_a_current_result():
    result = last_test_win(QUESTION, date(2026, 12, 20), RECORD)
    assert result is not None and result.stale
    assert result.match == HOBART and result.covered_through == CUTOFF


def test_unsupported_queries_or_invalid_citations_are_not_guessed():
    assert last_test_win("When did NZ last beat AUS in an ODI?", CUTOFF, RECORD) is None
    assert last_test_win("When did India last beat Australia in a Test?", CUTOFF, RECORD) is None
    assert last_test_win(QUESTION, date(2011, 11, 30), RECORD) is None
    assert last_test_win(QUESTION, CUTOFF, replace(RECORD, coverage_source="file:///not-a-source")) is None
    assert last_test_win(QUESTION, CUTOFF, replace(RECORD, wins=(replace(HOBART, source="https://user@example.com/"),))) is None
    assert last_test_win(QUESTION, CUTOFF, replace(RECORD, wins=(HOBART, HOBART))) is None
