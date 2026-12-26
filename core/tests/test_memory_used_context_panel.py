"""PRD-P05 (26 Dec 2026): the saved-facts panel beside an answer states what the answer was given, from the answer's used context only.

Synthetic data only. A fake link returns the Core's search shape, so no model, source or Core is needed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_memory_web

SOURCE_OLD = "The garage code is 1234."
OWNER_OLD = "The garage code is 9876."
NEW = "The garage code is 5555."


class FakeLink:
    def __init__(self, items):
        self.items = items

    def post(self, path, body):
        assert path == atlas_memory_web.SEARCH
        return {"items": self.items, "truncated": False}


def _source_then_correction():
    """A fact saved from a source (version 1), then corrected by the owner (version 2)."""
    return {
        "memory_id": "mem-garage",
        "text": NEW,
        "version": 2,
        "updated_at": "2026-12-25T10:00:00Z",
        "provenance": {"kind": "owner_correction"},
        "history": [{"version": 1, "text": SOURCE_OLD, "provenance": {"kind": "source", "source_id": "doc-garage"}}],
    }


def _owner_then_correction():
    item = _source_then_correction()
    item["history"] = [{"version": 1, "text": OWNER_OLD, "provenance": {"kind": "owner_statement"}}]
    return item


def test_a_fact_the_answer_used_at_its_current_version_is_stated_without_a_conflict():
    item = _source_then_correction()
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([item]), "task-1", "The garage code is 5555.", [{"memory_id": "mem-garage", "version": 2}])
    assert "This answer used this version." in panel and "Unresolved conflict" not in panel


def test_a_fact_the_answer_did_not_use_is_said_so_and_no_conflict_is_claimed():
    item = _source_then_correction()
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([item]), "task-1", "The garage code is 1234.", [])
    assert "This answer did not use this fact." in panel
    assert "Unresolved conflict" not in panel and "used version" not in panel


def test_an_older_used_version_from_a_source_with_its_words_in_the_answer_is_an_unresolved_conflict():
    item = _source_then_correction()
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([item]), "task-1", "The garage code is 1234.", [{"memory_id": "mem-garage", "version": 1}])
    assert "This answer used version 1; it is now version 2." in panel
    assert "Value the answer used: " + SOURCE_OLD in panel
    assert "Unresolved conflict" in panel and "Atlas has not changed your source." in panel


def test_an_older_used_version_that_the_answer_does_not_state_claims_no_conflict():
    item = _source_then_correction()
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([item]), "task-1", "The garage door is open.", [{"memory_id": "mem-garage", "version": 1}])
    assert "This answer used version 1; it is now version 2." in panel
    assert "Unresolved conflict" not in panel and "not a source conflict" not in panel


def test_an_older_owner_statement_stated_by_the_answer_is_the_owners_correction_not_a_source_conflict():
    item = _owner_then_correction()
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([item]), "task-1", "The garage code is 9876.", [{"memory_id": "mem-garage", "version": 1}])
    assert "Unresolved conflict" not in panel and "This is your correction, not a source conflict." in panel


def test_a_used_version_no_longer_in_the_history_is_said_to_be_not_shown_and_not_guessed():
    item = _source_then_correction()
    item["history"] = []
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([item]), "task-1", "The garage code is 1234.", [{"memory_id": "mem-garage", "version": 1}])
    assert "This answer used version 1, which is not shown here. It is now version 2." in panel
    assert "Unresolved conflict" not in panel and SOURCE_OLD not in panel


def test_the_panel_names_matches_not_used_facts_and_is_empty_without_matches():
    panel = atlas_memory_web.saved_facts_for_answer(FakeLink([_source_then_correction()]), "task-1", "", [])
    assert "These facts match your question." in panel
    assert atlas_memory_web.saved_facts_for_answer(FakeLink([]), "task-1", "", []) == ""


def test_the_separate_saved_facts_list_never_claims_a_conflict_from_the_words_of_an_answer():
    """The list used when no used context is known shows the earlier value but claims no conflict, whatever the answer text says."""
    panel = atlas_memory_web.saved_facts(FakeLink([_source_then_correction()]), "task-1")
    assert "Earlier value: " + SOURCE_OLD in panel and "no conflict is claimed here" in panel
    assert "Unresolved conflict" not in panel and "not a source conflict" not in panel
