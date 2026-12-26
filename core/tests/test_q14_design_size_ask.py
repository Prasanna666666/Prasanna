"""PRD-Q14: an Ask over the design-size folder (1,400 documents, no index) says what it did not read.

SYNTHETIC data only, generated here. The Ask reads a first batch of at most 200 files / 40 MB whatever the time, and further files only
within its time budget. A line in a file that was not read must never be reported as a complete search: the page names the unread count.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_chat_web  # noqa: E402

DOCUMENTS = 1_400
# the one line the look must find: a line of the first document, which a look that stops at its first batch does not reach
OLD_LINE = "D0-5"
QUESTION = "Where is D0-5 mentioned?"


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    docs = tmp_path_factory.mktemp("q14-ask") / "docs"
    docs.mkdir()
    for n in range(DOCUMENTS):
        (docs / f"doc-{n:04d}.txt").write_text(
            "\n".join(f"Line {i} of synthetic document {n} about boiler service reference D{n}-{i}." for i in range(40)), encoding="utf-8"
        )
    return docs


def _site(docs: Path):
    return SimpleNamespace(docs=docs, folder_unchanged=lambda: True)


def test_an_ask_over_1400_documents_within_its_budget_reads_all_and_says_nothing_was_left_out(folder, monkeypatch):
    monkeypatch.setattr(atlas_chat_web, "SHORTLIST_SECONDS", 60.0)
    page = atlas_chat_web.on_demand_documents(None, _site(folder), [OLD_LINE.casefold()], QUESTION)
    assert OLD_LINE in page  # the one line is found in the first document
    assert "were not read" not in page and "these results are partial" not in page


def test_an_ask_that_stops_at_its_first_batch_misses_a_line_and_says_how_many_files_it_did_not_read(folder, monkeypatch):
    monkeypatch.setattr(atlas_chat_web, "SHORTLIST_SECONDS", -1.0)  # the time budget is spent before the further files
    page = atlas_chat_web.on_demand_documents(None, _site(folder), [OLD_LINE.casefold()], QUESTION)
    unread = DOCUMENTS - atlas_chat_web.SHORTLIST_FILES
    assert OLD_LINE not in page  # the line sits in an unread file: it is not reported as found
    assert f"{unread} file(s) were not read" in page and "No matching line in the files read." in page
    assert "A first batch reads at most 200 files and 40 MB" in page and "200 file(s) read in full" in page
