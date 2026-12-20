"""UC-026: a ranked picture-model guess is labelled as inference wherever the photo page shows it; metadata results are not labelled so.
SYNTHETIC pictures in a temporary folder; the picture model is replaced by a fixed ranking (no model is downloaded)."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_web  # noqa: E402


def site_with_two_pictures(tmp_path: Path, monkeypatch) -> atlas_web.Site:
    docs = tmp_path / "docs"
    docs.mkdir()
    Image.new("RGB", (16, 16), (230, 20, 20)).save(docs / "red_square.png")
    Image.new("RGB", (16, 16), (20, 40, 230)).save(docs / "blue_square.png")
    monkeypatch.setattr(atlas_web, "fast_content_search", lambda folder, query, **kw: [("red_square.png", 0.9), ("blue_square.png", 0.1)])
    return atlas_web.Site(docs, save_topics=False)


def test_a_visual_guess_search_says_it_is_an_inference_on_the_page(tmp_path, monkeypatch):
    site = site_with_two_pictures(tmp_path, monkeypatch)
    page = atlas_web.render_photos(site, {"what": ["a red picture"]}).decode()
    assert "Visual guess:" in page and "inference, not a fact" in page
    assert "red_square.png" in page


def test_a_metadata_search_is_not_labelled_as_a_guess(tmp_path, monkeypatch):
    site = site_with_two_pictures(tmp_path, monkeypatch)
    page = atlas_web.render_photos(site, {"q": ["red"]}).decode()
    assert "Visual guess:" not in page
