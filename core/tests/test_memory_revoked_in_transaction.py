"""UC-024 (reviewer P1): owner revocation between the per-write check and the commit must write nothing, for every memory and draft write.

Each write runs through the owner-checked wrapper (service._OwnerCheckedWrites), as the app does. The owner is revoked inside the store:
for memory writes the revocation arms on the write's own BEGIN, so every check the write makes before COMMIT sees a revoked owner.
Draft writes are files, not SQL transactions; their revocation lands on the second check, the one made just before the file is replaced or removed.
Synthetic data only.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import KEY

from atlas_core.errors import CoreError
from atlas_core.mail_compose import DraftStore
from atlas_core.memory import MemoryStore
from atlas_core.service import DRAFT_WRITES, MEMORY_WRITES, _OwnerCheckedWrites

DRAFT_KEY = os.urandom(32)  # a DraftStore key is 32 random bytes, as in test_mail_compose
MSG = {"to": ["dana@example.invalid"], "subject": "Meeting", "body": "Tuesday at 10?"}
EDITED = {"to": ["dana@example.invalid"], "subject": "Meeting", "body": "Wednesday at 11?"}


@pytest.fixture
def world(tmp_path: Path):
    revoked = {"v": False, "armed": False}
    store = MemoryStore(tmp_path / "memory.db", KEY, lambda: datetime(2027, 2, 20, 9, tzinfo=UTC), known_source=lambda sid: sid == "doc-0001")
    store._conn.set_trace_callback(lambda sql: revoked.update(v=True) if revoked["armed"] and sql.lstrip().upper().startswith("BEGIN") else None)
    memory = _OwnerCheckedWrites(store, MEMORY_WRITES, lambda: not revoked["v"])
    yield store, memory, revoked
    store.close()


def _arm(revoked: dict) -> None:
    revoked["armed"] = True  # the owner is revoked when the write opens its transaction, before any check inside it


def _snapshot(store: MemoryStore, memory_id: str) -> dict:
    shown = store.get(memory_id)
    return {"text": shown["text"], "version": shown["version"], "expires_at": shown["expires_at"], "history": shown["history"]}


def test_remember_revoked_before_commit_writes_no_memory(world):
    store, memory, revoked = world
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.remember("Synthetic fact one")
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert store.search("", limit=None)["items"] == []


def test_correct_revoked_before_commit_keeps_the_value_and_writes_no_history(world):
    store, memory, revoked = world
    made = store.remember("Synthetic fact two")
    before = _snapshot(store, made["memory_id"])
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.correct(made["memory_id"], made["version"], "Synthetic corrected fact two")
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert _snapshot(store, made["memory_id"]) == before


def test_set_expiry_revoked_before_commit_leaves_the_expiry_unchanged(world):
    store, memory, revoked = world
    made = store.remember("Synthetic fact three")
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.set_expiry(made["memory_id"], made["version"], "2027-03-01T00:00:00+00:00")
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert store.get(made["memory_id"])["expires_at"] is None


def test_replace_commitment_revoked_before_commit_keeps_the_old_record_and_writes_no_new_one(world):
    store, memory, revoked = world
    old = store.remember("Synthetic appointment", topic="synthetic appointment", category="commitment")
    before = [item["memory_id"] for item in store.search("", category="commitment", limit=None)["items"]]
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.replace_commitment(old["memory_id"], "Synthetic appointment moved", "synthetic appointment", "commitment", old["version"])
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert [item["memory_id"] for item in store.search("", category="commitment", limit=None)["items"]] == before


def test_delete_revoked_before_commit_keeps_the_memory(world):
    store, memory, revoked = world
    made = store.remember("Synthetic fact four")
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.delete([made["memory_id"]])
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert store.get(made["memory_id"])["text"] == "Synthetic fact four"


def test_delete_at_version_revoked_before_commit_keeps_the_memory(world):
    store, memory, revoked = world
    made = store.remember("Synthetic fact five")
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.delete_at_version(made["memory_id"], made["version"])
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert store.get(made["memory_id"])["text"] == "Synthetic fact five"


def test_delete_reviewed_source_revoked_before_commit_keeps_every_memory(world):
    store, memory, revoked = world
    made = store.remember("Synthetic fact six", source={"source_id": "doc-0001"})
    review = store.privacy_matches("doc-0001")
    _arm(revoked)
    with pytest.raises(CoreError) as refused:
        memory.delete_reviewed_source(review["memory_ids"], {"source_id": "doc-0001", "snapshot": review["snapshot"]})
    assert refused.value.code == "forbidden"
    revoked["v"] = False
    assert store.get(made["memory_id"])["text"] == "Synthetic fact six"


def _draft_world(tmp_path: Path, allowed_checks: int):
    """Owner active for the first `allowed_checks` checks, revoked from then on: the wrapper's check passes, the store's check before the write does not."""
    calls = {"n": 0}

    def current() -> bool:
        calls["n"] += 1
        return calls["n"] <= allowed_checks

    return _OwnerCheckedWrites(DraftStore(tmp_path / "drafts", DRAFT_KEY), DRAFT_WRITES, current)


def test_draft_save_revoked_before_commit_keeps_the_saved_draft(tmp_path):
    store = DraftStore(tmp_path / "drafts", DRAFT_KEY)
    store.save("d1", MSG)
    guarded = _draft_world(tmp_path, allowed_checks=1)
    # the second owner check is the one just before the file is replaced
    with pytest.raises(CoreError) as refused:
        guarded.save("d1", EDITED)
    assert refused.value.code == "forbidden"
    assert store.load("d1") == MSG and store.ids() == ["d1"]
    assert list((tmp_path / "drafts").glob(".draft-*")) == []  # the temporary file is removed


def test_draft_save_revoked_before_commit_writes_no_new_draft(tmp_path):
    guarded = _draft_world(tmp_path, allowed_checks=1)
    with pytest.raises(CoreError) as refused:
        guarded.save("d2", MSG)
    assert refused.value.code == "forbidden"
    assert DraftStore(tmp_path / "drafts", DRAFT_KEY).ids() == []


def test_draft_delete_revoked_before_commit_keeps_the_draft(tmp_path):
    store = DraftStore(tmp_path / "drafts", DRAFT_KEY)
    store.save("d1", MSG)
    guarded = _draft_world(tmp_path, allowed_checks=1)
    with pytest.raises(CoreError) as refused:
        guarded.delete("d1")
    assert refused.value.code == "forbidden"
    assert store.load("d1") == MSG and store.ids() == ["d1"]
