"""UC-006, UC-028, UC-051: a memory's correction reaches later answers with its history; the owner can inspect, correct and expire each entry.
Synthetic data only."""

from __future__ import annotations

import pytest
from conftest import KEY, Clock

from atlas_core.errors import CoreError
from atlas_core.memory import MemoryStore


@pytest.fixture
def store(tmp_path):
    clock = Clock()
    s = MemoryStore(tmp_path / "memory.db", KEY, clock)
    s.clock = clock
    yield s
    s.close()


def test_a_correction_is_what_a_later_answer_uses_and_the_old_value_stays_in_the_history(store):
    first = store.remember("Dentist appointment is on 3 March", topic="dentist appointment", category="commitment")
    corrected = store.correct(first["memory_id"], first["version"], "Dentist appointment moved to 10 March")
    assert corrected["version"] == 2 and corrected["provenance"] == {"kind": "owner_correction"}
    assert corrected["history"][0]["text"] == "Dentist appointment is on 3 March"  # the prior value is kept with its provenance
    preview = store.context_preview("When is my dentist appointment")
    shown = repr(preview)
    assert "10 March" in shown and "3 March" not in shown  # the answer uses the corrected fact only
    assert store.search("dentist appointment", current_only=True)["items"][0]["text"] == "Dentist appointment moved to 10 March"


def test_the_owner_can_inspect_each_entry_with_its_provenance_version_and_expiry(store):
    kept = store.remember("Prefers morning flights", category="preference")
    listed = store.settings_page("flights")
    ids = [item["memory_id"] for item in listed["items"]]
    assert kept["memory_id"] in ids
    shown = store.get(kept["memory_id"])
    assert shown["provenance"] == {"kind": "owner_statement"}
    assert shown["version"] == 1 and shown["expires_at"] is None and shown["history"] == []


def test_the_owner_can_expire_an_entry_and_it_is_gone_from_answers_after_the_expiry_time(store):
    clock = store.clock
    entry = store.remember("Passport renewal is due", topic="passport renewal", category="commitment", expires_at="2026-12-25T00:00:00+00:00")
    assert "Passport renewal" in repr(store.context_preview("passport renewal"))
    clock.now = clock.now.replace(year=2026, month=12, day=26)  # after the expiry
    assert store.purge_expired() == [entry["memory_id"]]
    assert "Passport renewal" not in repr(store.context_preview("passport renewal"))
    with pytest.raises(CoreError):
        store.get(entry["memory_id"])  # deleted for good, not just hidden


def test_a_correction_from_a_stale_view_is_refused_so_an_older_screen_cannot_overwrite_a_newer_fact(store):
    entry = store.remember("Gym membership renews in June", category="commitment")
    store.correct(entry["memory_id"], entry["version"], "Gym membership renews in July")
    with pytest.raises(CoreError):
        store.correct(entry["memory_id"], entry["version"], "Gym membership renews in August")  # version 1 is no longer current
