"""PR #8 reviewer queue C: UC-024 far commitments are inspectable and reschedulable, held records can be repaired, and UC-006/UC-007
answers never return a corrected or deleted value. Synthetic people, codes and dates only."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from conftest import KEY

from atlas_core import occasions
from atlas_core.errors import CoreError
from atlas_core.memory import MemoryStore

TODAY = date(2027, 2, 20)


def store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(
        tmp_path / "memory.db",
        KEY,
        lambda: datetime(2027, 2, 20, 9, tzinfo=UTC),
        known_source=lambda source_id: source_id == "doc-0001",
    )


def _by_person(rows: list[dict], person: str) -> dict:
    [row] = [r for r in rows if r["person"] == person]
    return row


# -- UC-024: commitments outside the default horizon ------------------------------------------------------------------------------------


def test_a_commitment_beyond_the_default_horizon_is_listed_by_the_listing(tmp_path):
    memory = store(tmp_path)
    try:
        occasions.remember_date(memory, "Far Example", "anniversary", date(2000, 9, 1))  # next due 2027-09-01, about 193 days away
        listed = occasions.listing(memory, TODAY)
        assert _by_person(listed["commitments"], "Far Example")["days_left"] == 193
    finally:
        memory.close()


def test_a_far_commitment_listed_beyond_the_horizon_can_be_rescheduled_and_the_listing_shows_the_new_date(tmp_path):
    memory = store(tmp_path)
    try:
        occasions.remember_date(memory, "Far Example", "anniversary", date(2000, 9, 1))
        row = _by_person(occasions.listing(memory, TODAY)["commitments"], "Far Example")
        occasions.reschedule(memory, row["memory_id"], date(2027, 10, 1), row["version"])
        moved = _by_person(occasions.listing(memory, TODAY)["commitments"], "Far Example")
        assert (moved["due_on"], moved["days_left"]) == ("2027-10-01", 223)
    finally:
        memory.close()


def test_the_default_commitments_query_keeps_its_thirty_day_window(tmp_path):
    memory = store(tmp_path)
    try:
        occasions.remember_date(memory, "Far Example", "anniversary", date(2000, 9, 1))
        assert occasions.commitments(memory, TODAY) == []  # the window is unchanged for in-process callers
    finally:
        memory.close()


# -- UC-024: held records are repairable, not only removable -----------------------------------------------------------------------------


def test_a_held_edited_record_lists_its_version_and_can_be_repaired_to_a_commitment(tmp_path):
    memory = store(tmp_path)
    try:
        made = occasions.remember_date(memory, "Ana Example", "birthday", date(2027, 3, 1))
        memory.correct(made["memory_id"], made["version"], "Birthday of Ana: sometime in March")
        held = occasions.listing(memory, TODAY)["held"]
        assert held == [{"memory_id": made["memory_id"], "reason": "edited", "version": memory.get(made["memory_id"])["version"]}]
        occasions.repair_held(memory, made["memory_id"], memory.get(made["memory_id"])["version"], "Ana Example", "birthday", date(2027, 3, 4))
        listed = occasions.listing(memory, TODAY)
        assert listed["held"] == []
        assert _by_person(listed["commitments"], "Ana Example")["due_on"] == "2027-03-04"
    finally:
        memory.close()


def test_a_held_malformed_record_can_be_repaired_with_a_valid_name_and_kind(tmp_path):
    memory = store(tmp_path)
    try:
        bad = memory.remember("Birthday of 9bad: 2027-03-01 (yearly)", topic="occasion|9bad|birthday|2027-03-01|yearly", category="commitment")
        [held] = occasions.listing(memory, TODAY)["held"]
        assert held == {"memory_id": bad["memory_id"], "reason": "malformed", "version": bad["version"]}
        occasions.repair_held(memory, bad["memory_id"], bad["version"], "Ben Example", "birthday", date(2027, 3, 1))
        listed = occasions.listing(memory, TODAY)
        assert listed["held"] == [] and _by_person(listed["commitments"], "Ben Example")["due_on"] == "2027-03-01"
    finally:
        memory.close()


def test_a_held_repair_with_a_stale_version_is_a_conflict_and_changes_nothing(tmp_path):
    memory = store(tmp_path)
    try:
        made = occasions.remember_date(memory, "Ana Example", "birthday", date(2027, 3, 1))
        memory.correct(made["memory_id"], made["version"], "Birthday of Ana: sometime in March")
        with pytest.raises(CoreError) as refused:
            occasions.repair_held(memory, made["memory_id"], made["version"], "Ana Example", "birthday", date(2027, 3, 4))
        assert refused.value.code == "conflict"
        assert [h["reason"] for h in occasions.listing(memory, TODAY)["held"]] == ["edited"]
    finally:
        memory.close()


def test_a_repair_refuses_a_record_that_is_not_a_held_occasion(tmp_path):
    memory = store(tmp_path)
    try:
        pref = occasions.remember_preference(memory, "Ana Example", "Prefers a call")
        with pytest.raises(CoreError) as refused:
            occasions.repair_held(memory, pref["memory_id"], pref["version"], "Ana Example", "birthday", date(2027, 3, 4))
        assert refused.value.code == "not_found"
    finally:
        memory.close()


# -- UC-006 / UC-007: a correction or deletion followed by a question never returns the old value -----------------------------------------

OLD = "Quillfeather synthetic depot code is 1184"
NEW = "Quillfeather synthetic depot code is 7326"


def test_owner_statement_corrected_then_asked_returns_only_the_corrected_text(tmp_path):
    memory = store(tmp_path)
    try:
        made = memory.remember(OLD, topic="depot code")
        memory.correct(made["memory_id"], made["version"], NEW)
        preview = memory.context_preview("What is the depot code?")
        assert [item["text"] for item in preview["items"]] == [NEW]
        assert "1184" not in repr(preview)
    finally:
        memory.close()


def test_two_corrections_in_a_row_return_only_the_latest_text(tmp_path):
    memory = store(tmp_path)
    try:
        made = memory.remember(OLD, topic="depot code")
        second = memory.correct(made["memory_id"], made["version"], NEW)
        memory.correct(made["memory_id"], second["version"], "Quillfeather synthetic depot code is 9001")
        preview = memory.context_preview("What is the depot code?")
        assert [item["text"] for item in preview["items"]] == ["Quillfeather synthetic depot code is 9001"]
        assert "1184" not in repr(preview) and "7326" not in repr(preview)
    finally:
        memory.close()


def test_a_corrected_then_deleted_fact_is_not_returned_by_a_later_question(tmp_path):
    memory = store(tmp_path)
    try:
        made = memory.remember(OLD, topic="depot code")
        corrected = memory.correct(made["memory_id"], made["version"], NEW)
        memory.delete_at_version(made["memory_id"], corrected["version"])
        assert memory.context_preview("What is the depot code?")["items"] == []
        assert "1184" not in repr(memory.search("depot", limit=None)) and "7326" not in repr(memory.search("depot", limit=None))
    finally:
        memory.close()


def test_a_source_backed_fact_corrected_then_asked_returns_only_the_corrected_text(tmp_path):
    memory = store(tmp_path)
    try:
        made = memory.remember(OLD, topic="depot code", source={"source_id": "doc-0001", "location": "page 1"})
        memory.correct(made["memory_id"], made["version"], NEW)
        for accepted in (False, True):
            preview = memory.context_preview("What is the depot code?", accepted_task=accepted)
            assert [item["text"] for item in preview["items"]] == [NEW]
    finally:
        memory.close()


def test_a_source_backed_fact_deleted_then_asked_is_not_returned(tmp_path):
    memory = store(tmp_path)
    try:
        made = memory.remember(OLD, topic="depot code", source={"source_id": "doc-0001", "location": "page 1"})
        corrected = memory.correct(made["memory_id"], made["version"], NEW)
        memory.delete([made["memory_id"]])
        assert memory.context_preview("What is the depot code?")["items"] == []
        assert memory.context_preview("What is the depot code?", accepted_task=True)["items"] == []
        assert corrected["version"] == 2
    finally:
        memory.close()


def test_a_replaced_commitment_is_not_answered_with_its_old_text(tmp_path):
    memory = store(tmp_path)
    try:
        made = occasions.remember_date(memory, "Ana Example", "birthday", date(2027, 3, 1))
        occasions.reschedule(memory, made["memory_id"], date(2027, 3, 4), made["version"])
        old_topic = "occasion|Ana Example|birthday|2027-03-01|yearly"
        new_topic = "occasion|Ana Example|birthday|2027-03-04|yearly"
        assert memory.context_preview(old_topic)["items"] == []
        [item] = memory.context_preview(new_topic)["items"]
        assert item["text"] == "Birthday of Ana Example: 2027-03-04 (yearly)"
    finally:
        memory.close()
