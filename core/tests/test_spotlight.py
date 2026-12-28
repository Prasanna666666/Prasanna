from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from atlas_core.spotlight import SpotlightSearch, SpotlightUnavailable, spotlight_query


def test_spotlight_query_uses_all_terms_and_searches_name_and_content():
    query = spotlight_query('invoice Eindhoven')
    assert query == '(kMDItemTextContent == "*invoice*"cd || kMDItemFSName == "*invoice*"cd) && (kMDItemTextContent == "*Eindhoven*"cd || kMDItemFSName == "*Eindhoven*"cd)'


@pytest.mark.parametrize("value", ["", "   ", "a" * 81, "bad\nquery"])
def test_spotlight_query_rejects_empty_or_unbounded_terms(value):
    with pytest.raises(ValueError, match="spotlight_query_invalid"):
        spotlight_query(value)


def test_spotlight_escapes_query_operators_as_literal_text():
    assert spotlight_query('a"b') == '(kMDItemTextContent == "*a\\"b*"cd || kMDItemFSName == "*a\\"b*"cd)'


def test_spotlight_search_is_scoped_and_returns_only_existing_regular_files(tmp_path):
    root = tmp_path / "documents"
    root.mkdir()
    first = root / "invoice.pdf"
    first.write_bytes(b"pdf")
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"pdf")
    link = root / "outside-link.pdf"
    link.symlink_to(outside)

    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, f"{first}\n{link}\n{root / 'missing.pdf'}\n", "")

    found = SpotlightSearch(root, runner=runner, available=lambda: True).search("invoice")
    assert found == [first]
    assert calls[0][0][:3] == ["/usr/bin/mdfind", "-onlyin", str(root)]
    assert calls[0][1]["timeout"] == 3.0
    assert calls[0][1]["check"] is False


def test_spotlight_search_fails_closed_when_unavailable_or_timeout(tmp_path):
    root = tmp_path / "documents"
    root.mkdir()
    with pytest.raises(SpotlightUnavailable, match="spotlight_unavailable"):
        SpotlightSearch(root, available=lambda: False).search("invoice")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    with pytest.raises(SpotlightUnavailable, match="spotlight_unavailable"):
        SpotlightSearch(root, runner=timeout, available=lambda: True).search("invoice")
