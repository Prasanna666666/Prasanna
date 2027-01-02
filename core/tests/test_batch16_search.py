"""Batch 16: SRC-02 query exclusions and the normal-query path for unreadable and over-20 MB files. Synthetic data only."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_search
from atlas_query import matches
from atlas_search import search


# SRC-02: phrases in quotes and exclusion with a minus sign (regression guard; already built).
@pytest.mark.parametrize(
    ("query", "text", "expected"),
    [
        ('-"boiler gas"', "boiler oil", True),
        ('-"boiler gas"', "boiler gas", False),
        ('boiler -"gas oil"', "boiler gas", True),
        ('"boiler gas"-oil', "boiler gas", True),
        ("-(boiler OR gas)", "oil", True),
        ("-(boiler OR gas)", "gas", False),
        ("-serv*", "service", False),
        ("-serv*", "boiler", True),
    ],
)
def test_phrase_and_group_exclusions(query, text, expected):
    assert matches(query, text) is expected


@pytest.fixture
def mixed_folder(tmp_path):
    (tmp_path / "plain.txt").write_text("nothing\n", encoding="utf-8")
    (tmp_path / "broken.txt").write_bytes(b"Boiler \xff\xfe service\n")
    (tmp_path / "huge.txt").write_text("boiler boiler boiler boiler\n", encoding="utf-8")
    return tmp_path


def _over_limit(monkeypatch):
    monkeypatch.setattr(atlas_search, "MAX_FILE_BYTES", 20)  # huge.txt is over it; plain.txt and broken.txt are not


def test_unreadable_and_oversized_files_with_no_hit_are_not_reported_as_fully_searched(mixed_folder, monkeypatch):
    _over_limit(monkeypatch)
    result = search(mixed_folder, "zebra")
    assert result.hits == []
    assert result.state == "partial_no_results"
    assert result.skipped == ["huge.txt"] and result.unreadable == ["broken.txt"]


def test_the_notice_gives_the_reason_for_each_file_not_read(mixed_folder, monkeypatch):
    _over_limit(monkeypatch)
    result = search(mixed_folder, "zebra")
    assert "huge.txt" in result.notice and "over the size limit" in result.notice
    assert "broken.txt" in result.notice and "could not be read" in result.notice


def test_files_actually_read_are_counted_and_skipped_files_are_not(mixed_folder, monkeypatch):
    _over_limit(monkeypatch)
    result = search(mixed_folder, "zebra")
    # plain.txt is read; broken.txt is unreadable (not read); huge.txt is over the limit (not read).
    assert result.read == 1


def test_a_hit_with_skipped_files_is_partial_and_says_what_was_not_read(mixed_folder, monkeypatch):
    _over_limit(monkeypatch)
    result = search(mixed_folder, "nothing")
    assert result.state == "partial" and result.hits
    assert "huge.txt" in result.notice


def test_a_clean_folder_has_no_notice_and_is_fully_read(tmp_path):
    (tmp_path / "a.txt").write_text("boiler\n", encoding="utf-8")
    result = search(tmp_path, "boiler")
    assert result.state == "results"
    assert result.notice == "" and result.read == 1
