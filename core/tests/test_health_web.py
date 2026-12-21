"""SCR-01 (Health screen): the page shows the Core's summary escaped, and says so when no Core is connected. Synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_health_web import health_page, health_summary

SUMMARY = {
    "state": "ready",
    "reading_count": 2,
    "computed_by_code": True,
    "measures": [
        {
            "measure": "Resting heart rate",
            "unit": "bpm",
            "count": 2,
            "latest": {"date": "2026-10-02", "value": "58", "basis": "measured"},
            "minimum": "58",
            "maximum": "61",
            "average": "59.5",
            "average_is_rounded": False,
            "bases": ["measured"],
        }
    ],
}


def test_the_summary_is_shown_with_its_figures_and_sources():
    page = health_page(SUMMARY).decode()
    assert "Ready. Readings: 2." in page and "Resting heart rate" in page and "2026-10-02: 58 (measured)" in page and "59.5" in page


def test_a_measure_name_is_escaped_and_cannot_inject_markup():
    bad = {**SUMMARY, "measures": [{**SUMMARY["measures"][0], "measure": "<script>x</script>"}]}
    page = health_page(bad).decode()
    assert "<script>x</script>" not in page and "&lt;script&gt;" in page


def test_without_a_core_connection_the_page_says_so_and_shows_no_figures():
    page = health_page(None).decode()
    assert "Health is not connected" in page and "<table>" not in page


def test_a_core_reply_that_is_not_a_summary_is_treated_as_no_connection():
    assert health_summary(lambda path: {"error": "denied"}) is None
    assert health_summary(None) is None
    assert health_summary(lambda path: SUMMARY) == SUMMARY
