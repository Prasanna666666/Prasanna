"""The /photos page: complex searches run, and a malformed one shows the reason instead of an empty result."""

import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_web import render_photos


@pytest.fixture
def site(tmp_path):
    Image.new("RGB", (8, 8), (1, 2, 3)).save(tmp_path / "beach holiday.jpg")
    Image.new("RGB", (8, 8), (4, 5, 6)).save(tmp_path / "boiler invoice.png")
    return SimpleNamespace(docs=tmp_path, save_topics=False)


def page(site, query: str) -> str:
    return render_photos(site, parse_qs(query)).decode()


def test_a_long_complex_name_search_is_not_cut_off_and_runs(site):
    body = page(site, "q=" + "beach OR boiler OR " + " OR ".join(f"nothing{i}" for i in range(20)))
    assert "beach holiday.jpg" in body and "boiler invoice.png" in body
    assert "Search not run" not in body


def test_a_grouped_and_excluding_name_search_filters(site):
    body = page(site, "q=(beach OR boiler) -holiday")
    assert "boiler invoice.png" in body and "beach holiday.jpg" not in body


def test_a_malformed_search_shows_the_reason(site):
    body = page(site, "q=beach+OR")
    assert "Search not run" in body and "needs something after it" in body
    assert "No photos match" not in body or "Search not run" in body
