"""PRD-Q13: partial processing is reported as partial, with counts, and is never reported as complete. Synthetic reports only."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial

from atlas_core.coverage import build_coverage, required_limitations

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def report(**over):
    base = {"searched": 10, "total": 10, "pending": 0, "failed": 0, "scan_complete": True, "paused": None, "arrivals_queued": 0, "coverage_limited": False}
    return base | over


def test_a_source_with_every_item_searched_and_nothing_failed_is_complete():
    out = build_coverage(["mail"], {"mail": partial(report)}, NOW)
    assert out["state"] == "complete" and out["total"] == 10 and out["failed"] == [] and out["pending"] == []


def test_a_failed_item_makes_the_whole_answer_partial_and_names_the_reason_with_a_count():
    out = build_coverage(["documents"], {"documents": partial(report, failed=2, failed_reasons={"unreadable": 2})}, NOW)
    assert out["state"] == "partial"
    assert out["failed"] == [{"reason_code": "extraction_failed", "count": 2}]  # unreadable maps to its reason code, with its count
    assert "partial_work" in required_limitations(out)


def test_an_unsupported_file_is_partial_and_is_listed_as_unsupported_not_dropped():
    out = build_coverage(["documents"], {"documents": partial(report, unsupported=3)}, NOW)
    assert out["state"] == "partial"
    assert {"category": "unsupported_source", "count": 3} in out["pending"]
    assert "source_unsupported" in required_limitations(out)


def test_a_source_whose_total_is_limited_has_no_total_and_is_never_complete():
    out = build_coverage(["mail"], {"mail": partial(report, coverage_limited=True, total=999)}, NOW)
    assert out["state"] == "partial" and out["total"] is None  # the number of items it could not see is not guessed
    assert out["sources"][0]["total"] is None


def test_a_source_the_core_has_no_provider_for_is_partial_with_an_unknown_total():
    out = build_coverage(["calendar", "mail"], {"mail": partial(report)}, NOW)
    assert out["state"] == "partial" and out["total"] is None
    assert [s["state"] for s in out["sources"]] == ["partial", "complete"]  # calendar is reported, not left out


def test_a_source_still_scanning_is_indexing_not_complete_and_says_so():
    out = build_coverage(["photos"], {"photos": partial(report, scan_complete=False, pending=4)}, NOW)
    assert out["state"] == "indexing"
    assert {"category": "not_yet_indexed", "count": 4} in out["pending"]
    assert "indexing_incomplete" in required_limitations(out)


def test_the_overall_state_is_the_worst_of_its_sources_not_the_best():
    out = build_coverage(
        ["mail", "documents"],
        {"mail": partial(report), "documents": partial(report, failed=1, failed_reasons={"unreadable": 1})},
        NOW,
    )
    assert out["state"] == "partial"  # one complete source does not hide the other's failure
    assert {s["source_type"]: s["state"] for s in out["sources"]} == {"documents": "partial", "mail": "complete"}
