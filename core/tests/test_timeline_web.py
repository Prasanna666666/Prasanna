"""PHO-03 (photo timeline view): the website page shows the Core's timeline escaped, and says so when the Core cannot answer. Synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
from atlas_timeline_web import PATH, timeline_page, timeline_report

REPORT = {
    "state": "metadata_snapshot",
    "total_in_snapshot": 3,
    "input_capped": False,
    "latest": [
        {"id": "p" + "a" * 24, "taken_at": "2026-03-01T00:01:00+00:00", "kind": "video", "size": None, "favourite": False},
        {"id": "p" + "b" * 24, "taken_at": "2026-03-01T00:00:00+00:00", "kind": "photo", "size": "4032x3024", "favourite": False},
    ],
    "months": [{"month": "2026-03", "photos": 1, "videos": 1}, {"month": "2026-01", "photos": 1, "videos": 0}],
}


def test_the_timeline_lists_each_month_and_the_newest_items():
    page = timeline_page(REPORT).decode()
    assert "Photos and videos counted: 3." in page
    assert "<td>2026-03</td><td>1</td><td>1</td>" in page and "<td>2026-01</td><td>1</td><td>0</td>" in page
    assert "2026-03-01T00:00:00+00:00: photo, 4032x3024" in page and "2026-03-01T00:01:00+00:00: video</li>" in page
    assert "more photos than one timeline reads" not in page


def test_a_capped_timeline_says_so_and_values_are_escaped():
    bad = {**REPORT, "input_capped": True, "months": [{"month": "<b>x</b>", "photos": 1, "videos": 0}]}
    page = timeline_page(bad).decode()
    assert "more photos than one timeline reads" in page and "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page


def test_no_core_or_a_refusal_shows_the_not_available_state_and_an_unreadable_folder_says_so():
    assert timeline_report(None) is None and timeline_report(lambda path: None) is None
    assert "not available" in timeline_page(None).decode()
    assert "could not be read just now" in timeline_page({"state": "unavailable"}).decode()


def test_the_page_asks_the_core_for_exactly_the_timeline_route_and_the_link_allows_it():
    asked = []
    assert timeline_report(lambda path: asked.append(path) or REPORT) == REPORT and asked == [PATH]
    assert PATH in atlas_core_link.FETCH_PATHS
