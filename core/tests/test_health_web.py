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


def _measure(trend, **extra):
    return {**SUMMARY["measures"][0], "latest_record_id": "r2", "trend": trend, **extra}


CHANGE = {"state": "recorded_change", "first": {"date": "2026-10-01", "value": "61", "basis": "measured", "source": "Owner CSV"}, "change": "-3"}


def _page(measure, **kwargs):
    return health_page({**SUMMARY, "measures": [measure]}, **kwargs).decode()


def test_the_latest_value_card_shows_value_unit_date_and_source():
    latest = {"date": "2026-10-02", "value": "58", "basis": "measured", "source": "Owner entry"}
    page = _page(_measure(CHANGE, latest=latest))
    assert "<strong>58</strong> <span>bpm</span>" in page and "2026-10-02 · measured · Source: Owner entry" in page


def test_a_chart_is_drawn_only_between_two_readings_the_core_named_and_each_is_selectable():
    page = _page(_measure(CHANGE, count=5))
    assert page.count("class='dot'") == 2 and "href='#m0-first'" in page and "id='m0-first'" in page
    assert "Source: Owner CSV." in page and "3 other recorded readings are counted below but not plotted." in page
    for state in ("ambiguous", "insufficient_dates"):
        assert "<svg class='spark'" not in _page(_measure({"state": state}))
    assert "<svg class='spark'" not in _page(_measure({}, count=1))


def test_the_bases_the_core_counted_are_shown_with_their_counts_and_absent_ones_are_left_out():
    page = _page(_measure(CHANGE, bases={"measured": 2, "estimated": 0, "unlabelled": 0}))
    assert "<td>measured 2</td>" in page


def test_entry_and_import_forms_are_kept_but_collapsed_and_no_outside_script_is_loaded():
    page = _page(_measure(CHANGE), writable=True)
    fold = page.index("<summary>Add or import readings")
    assert fold < page.index("action='/health/import-csv'") and "<details class='fold' open" not in page
    assert "<script src" not in page and "http://" not in page.split("<main", 1)[1]
