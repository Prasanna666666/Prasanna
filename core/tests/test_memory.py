"""Governed memory (UC-006 correct a remembered fact, UC-028 governed memory, UC-L20 privacy request: the memory part). Synthetic facts only.

The store keeps provenance, confidence, times and expiry; a correction keeps the prior version and its provenance and only the corrected value is current;
deletion removes the record and every prior version from the file; an expired memory is never returned and is deleted. Over the signed API 1.1 the routes are
owner-only, strict, content-free in the log, and the memory survives a Core restart.
"""

from __future__ import annotations

from datetime import timedelta
from itertools import count
from pathlib import Path
from sqlite3 import connect as open_reader

import pytest
from conftest import KEY, Clock
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core import contracts
from atlas_core.errors import CoreError
from atlas_core.events import SafeLog
from atlas_core.memory import MemoryStore

MARKER = "Zorblax synthetic locker code is 4417"  # a synthetic fact whose words appear nowhere else
FIXED = "Zorblax synthetic locker code is 9902"


def _bytes_of(path: Path) -> bytes:
    return b"".join(p.read_bytes() for p in (path, Path(f"{path}-wal")) if p.exists())


@pytest.fixture
def store(tmp_path):
    clock = Clock()
    s = MemoryStore(tmp_path / "memory.db", KEY, clock, known_source=lambda source_id: source_id == "doc-0001")
    s.clock = clock
    yield s
    s.close()


# ---- the store ------------------------------------------------------------------------------------------------------------------------------------
def test_a_correction_keeps_the_prior_version_with_its_provenance_and_only_the_corrected_value_is_current(store):
    made = store.remember(MARKER, confidence="likely", source={"source_id": "doc-0001", "location": "page 2"})
    assert made["version"] == 1 and made["provenance"] == {"kind": "source", "source_id": "doc-0001", "location": "page 2"} and made["confidence"] == "likely"
    assert made["history"] == [] and made["created_at"] == made["updated_at"] and made["expires_at"] is None
    store.clock.advance(60)
    fixed = store.correct(made["memory_id"], 1, FIXED)
    assert (fixed["text"], fixed["version"], fixed["confidence"], fixed["provenance"]) == (FIXED, 2, "confirmed", {"kind": "owner_correction"})
    assert fixed["history"] == [
        {"version": 1, "text": MARKER, "provenance": made["provenance"], "confidence": "likely", "replaced_at": store.clock().isoformat()}
    ]  # the prior value and the source it came from are kept, auditable, never rewritten
    assert fixed["created_at"] == made["created_at"] and fixed["updated_at"] > made["updated_at"]
    assert [m["text"] for m in store.search("locker")["items"]] == [FIXED]  # later use reads the corrected value
    assert store.search("4417")["items"] == []  # the old value is no longer a current fact
    assert store.search("9902")["items"][0]["memory_id"] == made["memory_id"]
    contracts.validate("MemoryRecord", fixed, "1.1")


def test_a_stale_or_unchanged_correction_is_a_conflict_and_changes_nothing(store):
    made = store.remember(MARKER)
    store.correct(made["memory_id"], 1, FIXED)
    for version, text in ((1, "Zorblax synthetic locker code is 0000"), (2, FIXED)):
        with pytest.raises(CoreError) as e:
            store.correct(made["memory_id"], version, text)
        assert e.value.code == "conflict"
    now = store.get(made["memory_id"])
    assert (now["text"], now["version"], len(now["history"])) == (FIXED, 2, 1)
    for bad in ("", "   ", "line one\nline two", "x" * 2001):
        with pytest.raises(CoreError) as e:
            store.correct(made["memory_id"], 2, bad)
        assert e.value.code == "invalid_request"


def test_deleting_a_memory_removes_it_and_every_prior_version_from_the_file_with_a_content_free_receipt(tmp_path):
    path = tmp_path / "memory.db"
    s = MemoryStore(path, None, Clock())  # unencrypted ONLY here, so the file's bytes can be inspected for the text
    try:
        made = s.remember(MARKER)
        s.correct(made["memory_id"], 1, FIXED)
        keep = s.remember("Synthetic unrelated memory about a teapot")
        s._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert b"4417" in _bytes_of(path) and b"9902" in _bytes_of(path)  # the check below is meaningful: both versions were in the file
        receipt = s.delete([made["memory_id"], "mem-0000000000000000"])
        assert receipt == {
            "deleted": [made["memory_id"]],
            "not_found": ["mem-0000000000000000"],
            "deleted_at": receipt["deleted_at"],
            "versions_removed": 2,
            "residual_copies": "none",
        }
        contracts.validate("MemoryDeletionResult", receipt, "1.1")
        raw = _bytes_of(path)
        assert b"Zorblax" not in raw and b"4417" not in raw and b"9902" not in raw  # the record AND its history content are gone from the file
        assert b"teapot" in raw  # the other memory is untouched
        with pytest.raises(CoreError) as e:
            s.get(made["memory_id"])
        assert e.value.code == "not_found"
        audit = s.deletions()
        assert audit == {
            "items": [{"memory_id": made["memory_id"], "deleted_at": receipt["deleted_at"], "versions_removed": 2, "reason": "owner_request"}],
            "truncated": False,
        }
        assert [m["memory_id"] for m in s.search()["items"]] == [keep["memory_id"]]
    finally:
        s.close()


def test_deletion_reports_timeout_until_a_held_reader_stops_retaining_the_old_memory(tmp_path):
    path = tmp_path / "memory.db"
    store = MemoryStore(path, None, Clock())
    reader = open_reader(path)
    try:
        memory_id = store.remember(MARKER)["memory_id"]
        reader.execute("BEGIN")
        assert reader.execute("SELECT text FROM memories").fetchone() == (MARKER,)
        with pytest.raises(CoreError) as error:
            store.delete([memory_id])
        assert error.value.code == "timeout"
        assert reader.execute("SELECT text FROM memories").fetchone() == (MARKER,)
        assert store.search()["items"] == []
        assert b"Zorblax" in _bytes_of(path)

        reader.rollback()
        store.purge_expired()
        assert b"Zorblax" not in _bytes_of(path)
        receipt = store.delete([memory_id])
        assert receipt["deleted"] == [] and receipt["not_found"] == [memory_id] and receipt["residual_copies"] == "none"
        assert len(store.deletions()["items"]) == 1
    finally:
        reader.close()
        store.close()


def test_an_expired_memory_is_never_returned_and_is_deleted_for_good_with_an_expired_receipt(store):
    soon = (store.clock() + timedelta(hours=1)).isoformat()
    made = store.remember(MARKER, expires_at=soon)
    other = store.remember("Synthetic memory that does not expire")
    assert made["expires_at"] == soon and len(store.search()["items"]) == 2
    store.clock.advance(3600)  # exactly at the expiry: gone
    assert [m["memory_id"] for m in store.search()["items"]] == [other["memory_id"]]
    for call in (lambda: store.get(made["memory_id"]), lambda: store.correct(made["memory_id"], 1, FIXED)):
        with pytest.raises(CoreError) as e:
            call()
        assert e.value.code == "not_found"
    assert store._conn.execute("SELECT count(*) FROM memories WHERE memory_id=?", (made["memory_id"],)).fetchone()[0] == 0  # deleted, not hidden
    assert store.deletions()["items"][0] == {
        "memory_id": made["memory_id"],
        "deleted_at": store.clock().isoformat(),
        "versions_removed": 1,
        "reason": "expired",
    }


def test_the_owner_sets_and_clears_an_expiry_and_a_past_or_zoneless_expiry_is_refused(store):
    made = store.remember(MARKER)
    later = (store.clock() + timedelta(days=30)).isoformat()
    set_ = store.set_expiry(made["memory_id"], 1, later)
    assert set_["expires_at"] == later and set_["version"] == 1 and set_["text"] == MARKER
    assert store.set_expiry(made["memory_id"], 1, None)["expires_at"] is None
    for bad in ((store.clock() - timedelta(seconds=1)).isoformat(), "2030-01-01T00:00:00", "tomorrow"):
        with pytest.raises(CoreError) as e:
            store.set_expiry(made["memory_id"], 1, bad)
        assert e.value.code == "invalid_request"
    with pytest.raises(CoreError) as e:
        store.set_expiry(made["memory_id"], 2, later)
    assert e.value.code == "conflict"


def test_a_privacy_request_finds_every_memory_derived_from_a_source_including_one_since_corrected_and_deletes_them(store):
    cited = store.remember(MARKER, source={"source_id": "doc-0001"})
    store.correct(cited["memory_id"], 1, FIXED)  # its current value is the owner's, but it was derived from doc-0001
    also = store.remember("Synthetic second fact from the same file", source={"source_id": "doc-0001", "location": "row 3"})
    store.remember("Synthetic fact the owner said")
    found = store.search("", source_id="doc-0001")["items"]
    assert sorted(m["memory_id"] for m in found) == sorted([cited["memory_id"], also["memory_id"]])
    receipt = store.delete([m["memory_id"] for m in found])
    assert receipt["versions_removed"] == 3 and store.search("", source_id="doc-0001")["items"] == []
    assert [m["text"] for m in store.search()["items"]] == ["Synthetic fact the owner said"]


def test_a_memory_cannot_cite_a_source_the_core_does_not_hold(store):
    with pytest.raises(CoreError) as e:
        store.remember(MARKER, source={"source_id": "doc-unknown"})
    assert e.value.code == "not_found" and store.search()["items"] == []


def test_memories_and_their_history_persist_across_a_reopen_and_need_their_key(tmp_path):
    clock = Clock()
    first = MemoryStore(tmp_path / "memory.db", KEY, clock)
    made = first.remember(MARKER)
    first.correct(made["memory_id"], 1, FIXED)
    first.close()
    again = MemoryStore(tmp_path / "memory.db", KEY, clock)
    try:
        now = again.get(made["memory_id"])
        assert (now["text"], now["version"], [h["text"] for h in now["history"]]) == (FIXED, 2, [MARKER])
    finally:
        again.close()
    assert MARKER.encode() not in (tmp_path / "memory.db").read_bytes()  # encrypted at rest
    with pytest.raises(Exception, match="key"):
        MemoryStore(tmp_path / "memory.db", "f" * 64, clock)


# ---- the signed API 1.1 --------------------------------------------------------------------------------------------------------------------------------
class MemoryWorld(OpsWorld):
    def __init__(self, tmp, **extra):
        self.lines: list[str] = []
        super().__init__(tmp, memory_key=KEY + "y", log=SafeLog(self.lines.append), **extra)


@pytest.fixture
def mworld(tmp_path):
    w = MemoryWorld(tmp_path)
    w.build().start()
    yield w
    w.close()


def test_the_owner_remembers_corrects_and_searches_over_the_signed_api_and_the_memory_survives_a_core_restart(tmp_path):
    w = MemoryWorld(tmp_path)
    core = w.build()
    core.start()
    owner = w.client()
    made = owner.remember(MARKER, confidence="likely")
    contracts.validate("MemoryRecord", made, "1.1")
    fixed = owner.correct_memory(made["memory_id"], 1, FIXED)
    contracts.validate("MemoryRecord", fixed, "1.1")
    with pytest.raises(atlas_client.ClientError) as e:
        owner.correct_memory(made["memory_id"], 1, "Zorblax synthetic locker code is 1111")
    assert e.value.code == "conflict"
    found = owner.search_memory("locker")
    contracts.validate("MemoryList", found, "1.1")
    assert [(m["text"], m["version"], m["history"][0]["text"]) for m in found["items"]] == [(FIXED, 2, MARKER)]
    w.close()
    w.cores.clear()
    core2 = w.build()  # a restart of the same installation
    core2.start()
    try:
        after = w.client().search_memory("locker")["items"]
        assert [(m["memory_id"], m["text"], m["provenance"], [h["provenance"] for h in m["history"]]) for m in after] == [
            (made["memory_id"], FIXED, {"kind": "owner_correction"}, [{"kind": "owner_statement"}])
        ]
    finally:
        w.close()


def test_a_privacy_request_over_the_api_finds_deletes_and_audits_without_content(mworld):
    core, owner = mworld.cores[0], mworld.client()
    mworld.enable(core, "documents")
    core.tick()
    source_id = sorted(core.indexes["documents"].fingerprints())[0]
    cited = owner.remember(MARKER, source={"source_id": source_id, "location": "paragraph 1"})
    assert cited["provenance"] == {"kind": "source", "source_id": source_id, "location": "paragraph 1"}
    with pytest.raises(atlas_client.ClientError) as e:
        owner.remember(MARKER, source={"source_id": "doc-not-held"})
    assert e.value.code == "not_found"
    owner.remember("Synthetic fact the owner said")
    affected = owner.search_memory("", source_id=source_id)["items"]
    assert [m["memory_id"] for m in affected] == [cited["memory_id"]]
    receipt = owner.delete_memory([m["memory_id"] for m in affected])
    contracts.validate("MemoryDeletionResult", receipt, "1.1")
    assert receipt["deleted"] == [cited["memory_id"]] and receipt["versions_removed"] == 1
    audit = owner.memory_deletions()
    contracts.validate("MemoryDeletionList", audit, "1.1")
    assert [(i["memory_id"], i["reason"]) for i in audit["items"]] == [(cited["memory_id"], "owner_request")]
    assert owner.search_memory("", source_id=source_id)["items"] == []


def test_withdrawing_a_source_withholds_memories_that_cite_it_even_in_prior_versions(mworld):
    core, owner = mworld.cores[0], mworld.client()
    mworld.enable(core, "documents")
    core.tick()
    source_id = sorted(core.indexes["documents"].fingerprints())[0]
    cited = owner.remember(MARKER, source={"source_id": source_id})
    fixed = owner.correct_memory(cited["memory_id"], 1, FIXED)
    keep = owner.remember("Synthetic owner statement")
    grant = next(g for g in owner.consent()["grants"] if g["source_type"] == "documents" and not g["revoked"])

    owner.withdraw(grant["grant_id"])

    assert [m["memory_id"] for m in owner.search_memory("")["items"]] == [keep["memory_id"]]
    assert owner.search_memory("", source_id=source_id)["items"] == []
    with pytest.raises(atlas_client.ClientError) as e:
        owner.correct_memory(fixed["memory_id"], 2, "Synthetic replacement")
    assert e.value.code == "not_found"
    assert owner.delete_memory([fixed["memory_id"]])["versions_removed"] == 2


def test_the_owner_sets_an_expiry_over_the_api_and_the_background_tick_deletes_it_when_due(mworld):
    core, owner = mworld.cores[0], mworld.client()
    made = owner.remember(MARKER)
    due = (mworld.clock() + timedelta(minutes=5)).isoformat()
    assert owner.set_memory_expiry(made["memory_id"], 1, due)["expires_at"] == due
    mworld.clock.advance(301)
    core.tick()  # nobody reads memory: the tick still deletes it
    assert core.memory._conn.execute("SELECT count(*) FROM memories").fetchone()[0] == 0
    assert [(i["memory_id"], i["reason"]) for i in owner.memory_deletions()["items"]] == [(made["memory_id"], "expired")]


def test_a_paired_member_device_is_refused_every_memory_route_and_learns_nothing(mworld):
    owner, device = mworld.client(), mworld.device()
    made = owner.remember(MARKER)
    calls = (
        lambda: device.remember("Synthetic device fact"),
        lambda: device.search_memory(""),
        lambda: device.correct_memory(made["memory_id"], 1, FIXED),
        lambda: device.set_memory_expiry(made["memory_id"], 1, None),
        lambda: device.delete_memory([made["memory_id"]]),
        device.memory_deletions,
    )
    for call in calls:
        with pytest.raises(atlas_client.ClientError) as e:
            call()
        assert e.value.code == "forbidden"
    now = owner.search_memory("")["items"]
    assert [(m["text"], m["version"]) for m in now] == [(MARKER, 1)] and owner.memory_deletions()["items"] == []


def test_malformed_memory_requests_are_refused_by_the_strict_contract(mworld):
    owner = mworld.client()
    made = owner.remember(MARKER)
    bad = (
        ("/v1/memory/remember", {"text": MARKER, "extra": 1}),
        ("/v1/memory/remember", {"text": "two\nlines"}),
        ("/v1/memory/remember", {"text": MARKER, "confidence": "certain"}),
        ("/v1/memory/remember", {"text": MARKER, "source": {"source_id": "doc 1"}}),
        ("/v1/memory/search", {"query": "x", "limit": 5}),
        ("/v1/memory/correct", {"memory_id": made["memory_id"], "text": FIXED}),
        ("/v1/memory/expiry", {"memory_id": made["memory_id"], "expected_version": 1}),
        ("/v1/memory/delete", {"memory_ids": []}),
        ("/v1/memory/delete", {"memory_ids": [made["memory_id"], made["memory_id"]]}),
    )
    for path, body in bad:
        with pytest.raises(atlas_client.ClientError) as e:
            owner._json("POST", path, body)
        assert e.value.code == "invalid_request", (path, body)
    with pytest.raises(atlas_client.ClientError) as e:
        owner._json("GET", "/v1/memory/search")
    assert e.value.code == "invalid_request"
    assert [(m["text"], m["version"]) for m in owner.search_memory("")["items"]] == [(MARKER, 1)]


def test_memory_text_and_search_words_never_reach_the_log(mworld, monkeypatch):
    # Keep incidental request metadata from containing the short numeric secrets by chance.
    ids = count(1)
    monkeypatch.setattr("atlas_core.api.new_id", lambda: f"{next(ids):032x}")
    owner = mworld.client()
    made = owner.remember(MARKER)
    owner.correct_memory(made["memory_id"], 1, FIXED)
    owner.search_memory("Zorblax locker")
    with pytest.raises(atlas_client.ClientError):
        owner._json("POST", "/v1/memory/remember", {"text": "Zorblax\nbad"})
    owner.delete_memory([made["memory_id"]])
    log = "\n".join(mworld.lines)
    assert mworld.lines and "Zorblax" not in log and "4417" not in log and "9902" not in log and "locker" not in log


def test_a_core_without_a_memory_key_serves_no_memory_routes(tmp_path):
    bare = OpsWorld(tmp_path)
    core = bare.build()
    core.start()
    try:
        with pytest.raises(atlas_client.ClientError) as e:
            bare.client().remember(MARKER)
        assert e.value.code == "not_found" and core.memory is None and not (tmp_path / "core" / "memory.db").exists()
    finally:
        bare.close()
