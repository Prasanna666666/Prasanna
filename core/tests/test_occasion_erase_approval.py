"""PRD-4-09 (PRD 4.4 category 3): closing a one-off occasion and discarding a held occasion record erase memory.
Erasure is irreversible, so neither path may erase without an approval. Synthetic data only."""

from __future__ import annotations

import pytest
from conftest import KEY, World

from atlas_core.errors import CoreError
from atlas_core.memory import MemoryStore
from atlas_core.service import OccasionsAdapter


def _store(tmp_path):
    world = World(tmp_path, [])
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    adapter = OccasionsAdapter(store, lambda: world.clock().date())
    return store, adapter


def test_closing_a_one_off_occasion_without_approval_erases_nothing(tmp_path):
    store, adapter = _store(tmp_path)
    try:
        made = adapter.remember_date("Ana", "visit", __import__("datetime").date(2026, 12, 1), yearly=False)
        with pytest.raises(CoreError):
            adapter.mark_done(made["memory_id"])
        assert store.get(made["memory_id"])["memory_id"] == made["memory_id"]
    finally:
        store.close()


def test_discarding_a_held_occasion_without_approval_erases_nothing(tmp_path):
    store, adapter = _store(tmp_path)
    try:
        made = adapter.remember_date("Sam", "birthday", __import__("datetime").date(2026, 12, 1), yearly=True)
        store.correct(made["memory_id"], made["version"], "Sam's birthday moved to 2 Dec")
        with pytest.raises(CoreError):
            adapter.discard_held(made["memory_id"])
        assert store.get(made["memory_id"])["memory_id"] == made["memory_id"]
    finally:
        store.close()
