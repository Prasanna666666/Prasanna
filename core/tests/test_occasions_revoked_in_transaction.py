"""UC-024 (reviewer P1): owner revocation between the per-write check and the SQL commit must write nothing.

The owner is revoked inside the memory port, after the new row is inserted and immediately before COMMIT.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from conftest import KEY

from atlas_core.errors import CoreError
from atlas_core.memory import MemoryStore
from atlas_core.service import OccasionsAdapter

WRITE_FUNCTIONS = frozenset({"remember", "replace_commitment"})


def _world(tmp_path: Path, revoked: dict[str, bool]):
    store = MemoryStore(tmp_path / "memory.db", KEY, lambda: datetime(2027, 2, 20, 9, tzinfo=UTC), known_source=lambda sid: sid == "doc-0001")
    adapter = OccasionsAdapter(store, lambda: date(2027, 2, 20)).for_owner(lambda: not revoked["v"])
    return store, adapter


def _revoke_before_commit(store: MemoryStore, revoked: dict[str, bool], monkeypatch: pytest.MonkeyPatch) -> None:
    real = store._visible_view  # called inside the write transaction, after the INSERT and before COMMIT

    def revoke_then_view(row):
        if sys._getframe(1).f_code.co_name in WRITE_FUNCTIONS:  # only the write's own pre-commit view, not an earlier read
            revoked["v"] = True  # the owner is revoked after the wrapper's check, before the commit
        return real(row)

    monkeypatch.setattr(store, "_visible_view", revoke_then_view)


def test_owner_revoked_inside_the_transaction_saves_no_occasion_row(tmp_path, monkeypatch):
    revoked = {"v": False}
    store, adapter = _world(tmp_path, revoked)
    try:
        _revoke_before_commit(store, revoked, monkeypatch)
        with pytest.raises(CoreError) as refused:
            adapter.remember_date("Sam", "birthday", date(2026, 12, 1), yearly=True)
        assert refused.value.code == "forbidden"
        revoked["v"] = False  # read back with the owner active again: the revoked write left no row behind
        assert store.search("", category="commitment", limit=None)["items"] == []
    finally:
        store.close()


def test_owner_revoked_inside_the_transaction_keeps_the_old_commitment_on_replace(tmp_path, monkeypatch):
    revoked = {"v": False}
    store, adapter = _world(tmp_path, revoked)
    try:
        saved = adapter.remember_date("Sam", "birthday", date(2026, 12, 1), yearly=True)
        before = store.search("", category="commitment", limit=None)["items"]
        assert len(before) == 1
        _revoke_before_commit(store, revoked, monkeypatch)
        with pytest.raises(CoreError) as refused:
            adapter.reschedule(saved["memory_id"], date(2026, 12, 2), expected_version=before[0]["version"])
        assert refused.value.code == "forbidden"
        revoked["v"] = False
        after = store.search("", category="commitment", limit=None)["items"]
        assert [item["memory_id"] for item in after] == [item["memory_id"] for item in before]  # the old record stays, no new one
    finally:
        store.close()
