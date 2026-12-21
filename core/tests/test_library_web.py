"""Document search through the Core's library route (API 1.1). Synthetic only: a fake Core reply, no real documents or Core."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_setup
import atlas_library_web as library_web


def fake_post(reply):
    calls = []

    def post(path, body):
        calls.append((path, body))
        return reply

    return post, calls


def test_the_search_asks_the_core_for_documents_only():
    post, calls = fake_post({"state": "no_results", "results": [], "coverage": []})
    library_web.search(post, "invoice")
    assert calls == [("/v1/library/search", {"query": "invoice", "scope": ["documents"]})]


def test_a_reply_the_page_does_not_understand_falls_back_to_none():
    assert library_web.search(fake_post({"state": "weird"})[0], "x") is None
    assert library_web.search(fake_post(None)[0], "x") is None


def test_results_show_their_source_and_excerpt_escaped():
    reply = {
        "state": "results",
        "results": [{"source_id": "s1", "source_type": "documents", "title": "<b>Plan</b>", "excerpt": "Ship <script>", "locator_kind": "page"}],
        "coverage": [{"source_type": "documents", "total": 4, "searched": 4, "complete": True}],
    }
    html = library_web.render("plan", reply)
    assert "&lt;b&gt;Plan&lt;/b&gt;" in html and "&lt;script&gt;" in html and "<script>" not in html
    assert "4 of 4 read" in html and "(not complete)" not in html


def test_partial_coverage_is_labelled_and_never_shown_as_complete():
    reply = {
        "state": "partial_no_results",
        "results": [],
        "coverage": [{"source_type": "documents", "total": 10, "searched": 3, "complete": False}],
    }
    html = library_web.render("tax", reply)
    assert "some documents are not searched yet" in html.lower()
    assert "3 of 10 read (not complete)" in html


def test_the_launcher_gives_the_core_the_documents_folder(tmp_path):
    command = atlas_core_setup.core_command("python", tmp_path, tmp_path / "core.sock", tmp_path / "Docs")
    assert ["--documents-source", f"documents={tmp_path / 'Docs'}"] == command[-4:-2]
    assert ["--photos-source", f"photos={tmp_path / 'Docs'}"] == command[-2:]
    assert "--documents-source" not in atlas_core_setup.core_command("python", tmp_path, tmp_path / "core.sock")


def test_the_run_passes_the_website_documents_folder_to_the_core(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(atlas_core_setup, "setup", lambda command, sock, key: seen.append(command) or None)
    monkeypatch.setattr(atlas_core_setup.subprocess, "call", lambda args, **kwargs: 0)
    atlas_core_setup.run("python", tmp_path / "core", ["--docs", str(tmp_path / "Docs")])
    assert f"documents={tmp_path / 'Docs'}" in seen[0]


def test_a_denied_core_search_falls_back_to_the_folder_search():
    assert library_web.search(fake_post({"state": "denied", "results": [], "coverage": []})[0], "x") is None
