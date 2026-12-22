"""The home search answer: results from the Core's fetch, with sources and coverage, escaped; a withheld answer shows no results."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_search_web


def test_results_show_their_source_and_coverage_and_text_is_escaped():
    reply = {
        "state": "ok",
        "results": [
            {"source_type": "documents", "source_id": "d1", "title": "Lease <b>", "when": "2026-03-01", "score": 2, "text": "deposit & rent"},
            {"source_type": "photos", "source_id": "p1", "title": "IMG_1.HEIC", "score": 1, "detail": {"size_bytes": 99}},
        ],
        "coverage": [
            {"source_type": "documents", "searched": True, "complete": True, "total": 4, "matched": 1},
            {"source_type": "mail", "searched": False, "reason": "filter_not_supported", "complete": False, "total": 9},
        ],
    }
    html_out = atlas_search_web.results_html("<script>lease", reply)
    assert "2 results for “&lt;script&gt;lease”" in html_out and "<script>lease" not in html_out
    assert "Lease &lt;b&gt;" in html_out and "deposit &amp; rent" in html_out and "99 bytes" in html_out
    assert "searched, complete" in html_out and "this source cannot apply the filter" in html_out


def test_a_withheld_answer_shows_no_results():
    out = atlas_search_web.results_html("lease", {"state": "withheld", "results": [], "coverage": []})
    assert "no results are shown" in out and "<li>" not in out
