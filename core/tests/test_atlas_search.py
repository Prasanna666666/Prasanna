"""Direct folder search (docs/WEB_SEARCH_REQUIREMENTS.md). Synthetic data only."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from atlas_search import MAX_FILE_BYTES, search  # noqa: E402


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "invoice.txt").write_text("Total due 1250.50 euro\nPaid on 2026-03-14\nBoiler service visit\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("# Plan\nBoiler service next month\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "greek.txt").write_text("Καλημέρα κόσμε\n", encoding="utf-8")
    return tmp_path


def pairs(result):
    return [(h.file, h.line) for h in result.hits]


def test_case_insensitive_all_words_any_order_with_exact_lines(folder):
    result = search(folder, "SERVICE boiler")
    assert result.state == "results"
    assert pairs(result) == [("invoice.txt", 3), ("notes.md", 2)]
    assert result.hits[0].excerpt == "Boiler service visit"  # verbatim, not rewritten


def test_every_word_must_be_present_in_the_same_line(folder):
    assert search(folder, "total paid").state == "no_results"  # both words exist, not on one line


def test_unicode_is_matched_case_insensitively(folder):
    assert pairs(search(folder, "καλημέρα")) == [("sub/greek.txt", 1)]
    assert pairs(search(folder, "ΚΌΣΜΕ")) == [("sub/greek.txt", 1)]


def test_empty_and_oversized_queries_are_refused(folder):
    assert search(folder, "   ").state == "refused"
    assert search(folder, "x" * 301).state == "refused"


def test_undecodable_file_is_reported_not_guessed(folder):
    (folder / "broken.txt").write_bytes(b"Boiler \xff\xfe service\n")
    result = search(folder, "boiler")
    assert "broken.txt" in result.unreadable
    assert all(h.file != "broken.txt" for h in result.hits)
    assert result.state == "partial"


def test_hidden_folders_and_unsupported_types_are_ignored(folder):
    (folder / ".secret.txt").write_text("boiler\n", encoding="utf-8")
    (folder / ".hidden").mkdir()
    (folder / ".hidden" / "a.txt").write_text("boiler\n", encoding="utf-8")
    (folder / "scan.pdf").write_bytes(b"%PDF boiler")
    assert [h.file for h in search(folder, "boiler").hits] == ["invoice.txt", "notes.md"]


def test_symbolic_links_are_not_followed(folder, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "elsewhere.txt"
    outside.write_text("boiler\n", encoding="utf-8")
    (folder / "link.txt").symlink_to(outside)
    assert all(h.file != "link.txt" for h in search(folder, "boiler").hits)


def test_an_oversized_file_is_skipped_and_reported(folder, monkeypatch):
    import atlas_search

    monkeypatch.setattr(atlas_search, "MAX_FILE_BYTES", 10)
    result = search(folder, "boiler")
    assert "invoice.txt" in result.skipped and not result.hits


def test_changes_on_disk_are_seen_at_the_next_search_with_nothing_stored(folder):
    assert search(folder, "boiler").state == "results"
    (folder / "invoice.txt").write_text("Nothing here\n", encoding="utf-8")
    assert [h.file for h in search(folder, "boiler").hits] == ["notes.md"]
