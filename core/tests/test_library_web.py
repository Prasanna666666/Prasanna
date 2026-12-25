"""Document search through the Core's library route (API 1.1). Synthetic only: a fake Core reply, no real documents or Core."""

import hashlib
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


# ---- R85 item 9 / DOC-04: a comparison discloses its fact and line limits and never calls a limited fact unmatched ----


def _two_files(monkeypatch, left: str, right: str):
    from atlas_attach_web import Attached, Reading

    texts = {"left.txt": left, "right.txt": right}

    def read(site, name):
        return Attached(name=name, data=texts[name].encode(), reading=Reading(text=texts[name])), ""

    monkeypatch.setattr(library_web, "_read", read)
    return library_web.compare_two(None, ["left.txt", "right.txt"])


def _only_in(page: str, name: str) -> str:
    start = page.index(f"<h3>Only in {name}</h3>")
    return page[start : page.index("</section>", start)]


def test_an_ordinary_comparison_of_two_versions_lists_the_changed_lines_and_the_facts_only_in_one(monkeypatch):
    left = "Lease\nRent due 2030-03-01\nDeposit EUR 900.00\nTerms the same"
    right = "Lease\nRent due 2030-04-01\nDeposit EUR 900.00\nTerms the same"
    page = _two_files(monkeypatch, left, right)
    assert "2030-03-01" in _only_in(page, "left.txt") and "2030-04-01" in _only_in(page, "right.txt")
    assert "EUR 900.00" not in _only_in(page, "left.txt") and "<tr class=changed>" in page
    assert "Only the first" not in page and "were not checked" not in page


def test_a_fact_beyond_the_fact_limit_of_the_other_file_is_not_claimed_unmatched(monkeypatch):
    """The right file's 13th date is past the 12 shown for it; the left file's date may be that one, so no 'only in left' claim is made."""
    left = "Pay 2030-03-01"
    right = "\n".join(f"Visit 2030-01-{day:02d}" for day in range(1, 13)) + "\nPay 2030-03-01"
    page = _two_files(monkeypatch, left, right)
    assert "2030-03-01" not in _only_in(page, "left.txt")
    assert "Date: not checked against right.txt" in page and "more than 12" in page
    assert "2030-01-01" in _only_in(page, "right.txt")  # the first dates are checked and really are not in the left file


def test_a_file_with_more_facts_than_the_limit_says_how_many_were_checked(monkeypatch):
    left = "\n".join(f"Pay EUR {n}.00" for n in range(1, 16))
    right = "Pay EUR 1.00"
    page = _two_files(monkeypatch, left, right)
    assert "left.txt: only the first 12 amount values were checked" in page.lower()
    assert "Amount: not checked against left.txt" in _only_in(page, "right.txt")  # left is over its limit, so right's amount is not claimed unmatched
    assert "not checked against right.txt" not in page  # right is not over its limit
    assert "EUR 1.00" not in _only_in(page, "left.txt")  # it is in both, so it is not claimed unmatched
    assert "EUR 13.00" not in _only_in(page, "left.txt")  # past the limit on the left: not listed as unmatched either


# ---- R85 item 8 / DOC-04: a document page shows its location and the version of the exact text it shows, and what was not read ----


def test_a_document_page_shows_its_location_its_version_and_what_was_not_read(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from atlas_attach_web import Attached, Reading

    texts = {
        "letter.txt": Reading(text="Rent EUR 900.00"),
        "letter (2).txt": Reading(text="Rent EUR 950.00", note="Partly read: page 2 has parts that are only a picture and were not read."),
    }
    for name, reading in texts.items():
        (tmp_path / name).write_text(reading.text, encoding="utf-8")

    def read(site, name):
        return Attached(name=name, data=(tmp_path / name).read_bytes(), reading=texts[name]), ""

    monkeypatch.setattr(library_web, "_read", read)
    site = SimpleNamespace(docs=tmp_path)
    first = library_web._record(site, "letter.txt", {})
    second = library_web._record(site, "letter (2).txt", {})
    assert "Location: letter.txt" in first and "Location: letter (2).txt" in second
    version = lambda name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()[:12]  # noqa: E731 - a one-line helper
    assert f"Version: {version('letter.txt')}" in first and f"Version: {version('letter (2).txt')}" in second
    assert version("letter.txt") != version("letter (2).txt")
    assert "Partly read: page 2 has parts that are only a picture and were not read." in second and "Partly read" not in first


# ---- R91 lane B / DOC-04: a comparison with a partly read file never says 'Only in' for a fact that may be in the unread part ----


def _partial_pair(monkeypatch, left: str, right: str, note: str):
    from atlas_attach_web import Attached, Reading

    readings = {"left.txt": Reading(text=left, note=note), "right.txt": Reading(text=right)}

    def read(site, name):
        return Attached(name=name, data=readings[name].text.encode(), reading=readings[name]), ""

    monkeypatch.setattr(library_web, "_read", read)
    return library_web.compare_two(None, ["left.txt", "right.txt"])


def test_a_partly_read_file_is_disclosed_and_its_missing_facts_are_not_claimed_unmatched(monkeypatch):
    note = "Partly read: page 2 has parts that are only a picture and were not read."
    page = _partial_pair(monkeypatch, "Rent due 2030-03-01", "Rent due 2030-04-01\nDeposit EUR 900.00", note)
    assert note in page and "2030-03-01" in _only_in(page, "left.txt")  # read in full on the left, absent from the whole of the right
    assert "2030-04-01" not in _only_in(page, "right.txt") and "EUR 900.00" not in _only_in(page, "right.txt")  # may be in left's unread part
    assert "left.txt was only partly read" in page
