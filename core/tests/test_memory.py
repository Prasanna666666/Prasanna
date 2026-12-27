"""Governed memory (UC-006 correct a remembered fact, UC-028 governed memory, UC-L20 privacy request: the memory part). Synthetic facts only.

The store keeps provenance, confidence, times and expiry; a correction keeps the prior version and its provenance and only the corrected value is current;
deletion removes the record and every prior version from the file; an expired memory is never returned and is deleted. Over the signed API 1.1 the routes are
owner-only, strict, content-free in the log, and the memory survives a Core restart.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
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
    wal = Path(f"{path}-wal")
    original = "TestOnlyDeletedOriginalVioletHarbourMarker"
    corrected = "TestOnlyDeletedCorrectionSummitGlassMarker"
    retained = "TestOnlyRetainedRecordLindenAlmanacMarker"
    s = MemoryStore(path, None, Clock())  # unencrypted ONLY here, so the file's bytes can be inspected for the text
    try:
        made = s.remember(original)
        s.correct(made["memory_id"], 1, corrected)
        keep = s.remember(retained)
        s._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = path.read_bytes()
        assert all(text.encode() in before for text in (original, corrected, retained))
        receipt = s.delete([made["memory_id"], "mem-0000000000000000"])
        assert receipt == {
            "deleted": [made["memory_id"]],
            "not_found": ["mem-0000000000000000"],
            "deleted_at": receipt["deleted_at"],
            "versions_removed": 2,
            "residual_copies": "none",
        }
        contracts.validate("MemoryDeletionResult", receipt, "1.1")
        database = path.read_bytes()
        journal = wal.read_bytes() if wal.exists() else b""
        for remaining_bytes in (database, journal):
            # Short random hex fragments can appear inside receipt IDs and are not deleted memory content.
            assert original.encode() not in remaining_bytes and corrected.encode() not in remaining_bytes
        assert retained.encode() in database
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
        with pytest.raises(CoreError) as audit:
            store.deletions()
        assert audit.value.code == "timeout"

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


def owner_delete(owner, memory_ids):
    """The owner's approval flow for a memory deletion (PRD 4.4 category 3) through the client: held, approved, then deleted."""
    held = owner.delete_memory(memory_ids)
    assert held["status"] == "needs_approval" and held["code"] == "category_3"
    assert owner.approve(held["approval_id"])
    return owner.delete_memory(memory_ids, approval_id=held["approval_id"])


def erase_approved(call, body, *, status=200):
    """PRD 4.4 category 3 in the tests: the held answer, the owner's approval (/v1/actions/approve), then the approved deletion, whose body is returned."""
    held = call("POST", "/v1/memory/delete", body)
    assert held["status"] == "needs_approval" and held["code"] == "category_3"
    call("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]})
    return call("POST", "/v1/memory/delete", {**body, "approval_id": held["approval_id"]}, status=status)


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
    mworld.wait_indexed(core)
    source_id = sorted(core.indexes["documents"].fingerprints())[0]
    cited = owner.remember(MARKER, source={"source_id": source_id, "location": "paragraph 1"})
    assert cited["provenance"] == {"kind": "source", "source_id": source_id, "location": "paragraph 1"}
    with pytest.raises(atlas_client.ClientError) as e:
        owner.remember(MARKER, source={"source_id": "doc-not-held"})
    assert e.value.code == "not_found"
    owner.remember("Synthetic fact the owner said")
    affected = owner.search_memory("", source_id=source_id)["items"]
    assert [m["memory_id"] for m in affected] == [cited["memory_id"]]
    receipt = owner_delete(owner, [m["memory_id"] for m in affected])
    contracts.validate("MemoryDeletionResult", receipt, "1.1")
    assert receipt["deleted"] == [cited["memory_id"]] and receipt["versions_removed"] == 1
    audit = owner.memory_deletions()
    contracts.validate("MemoryDeletionList", audit, "1.1")
    assert [(i["memory_id"], i["reason"]) for i in audit["items"]] == [(cited["memory_id"], "owner_request")]
    assert owner.search_memory("", source_id=source_id)["items"] == []


def test_withdrawing_a_source_withholds_memories_that_cite_it_even_in_prior_versions(mworld):
    core, owner = mworld.cores[0], mworld.client()
    mworld.enable(core, "documents")
    mworld.wait_indexed(core)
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
    assert owner_delete(owner, [fixed["memory_id"]])["versions_removed"] == 2


def test_the_owner_sets_an_expiry_over_the_api_and_the_background_tick_deletes_it_when_due(mworld):
    core, owner = mworld.cores[0], mworld.client()
    memory = core.memory
    assert memory is not None

    def row_count():
        # A raw count never sweeps expiry; only the real background worker can remove the row.
        with memory._lock:
            return memory._conn.execute("SELECT count(*) FROM memories").fetchone()[0]

    made = owner.remember(MARKER)
    due = (mworld.clock() + timedelta(minutes=5)).isoformat()
    assert owner.set_memory_expiry(made["memory_id"], 1, due)["expires_at"] == due
    assert row_count() == 1
    mworld.clock.advance(301)
    deadline = time.monotonic() + 5.0
    rows = row_count()
    while rows and time.monotonic() < deadline:
        time.sleep(0.05)
        rows = row_count()
    assert rows == 0, "the automatic maintenance worker did not delete the due memory"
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
    assert e.value.code == "method_not_allowed"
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
    owner_delete(owner, [made["memory_id"]])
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


def test_portable_signed_privacy_deletion_after_source_withdrawal(tmp_path):
    """Actual encrypted stores and signed handler; no Unix transport needed for this proof."""
    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = MemoryWorld(tmp_path)
    core = world.build()

    def call(method, path, body=None, *, member=False):
        key, client = (world.device_key, "phone-device-0001") if member else (world.key, "client-mac-0001")
        raw = json.dumps(body).encode() if body is not None else b""
        headers = sign_request(key, client, method, path, raw, world.clock(), version="1.1")
        response = core.api.handle(Request(method, path, headers, raw))
        return response.status, json.loads(response.body)

    try:
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        source_id = sorted(index.fingerprints())[0]
        remember, lookup, correct = "/v1/memory/remember", "/v1/memory/search", "/v1/memory/correct"
        status, original = call("POST", remember, {"text": "PRIVATE_SYNTHETIC_PROVENANCE_MARKER", "source": {"source_id": source_id}})
        assert status == 201
        key = original["memory_id"]
        assert call("POST", correct, {"memory_id": key, "expected_version": 1, "text": "PRIVATE_SYNTHETIC_CORRECTION_MARKER"})[0] == 200
        assert call("POST", lookup, {"query": ""}, member=True)[0] == 403
        assert [x["memory_id"] for x in call("POST", lookup, {"query": "", "source_id": source_id})[1]["items"]] == [key]

        core.designation.withdraw("documents", "synthetic-owner-revocation")
        assert call("POST", lookup, {"query": ""}) == (200, {"items": [], "truncated": False})
        assert call("POST", correct, {"memory_id": key, "expected_version": 2, "text": "replacement"})[0] == 404
        status, held = call("POST", "/v1/memory/delete", {"memory_ids": [key]})
        assert status == 200 and held["status"] == "needs_approval" and held["code"] == "category_3"
        call("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]})
        status, receipt = call("POST", "/v1/memory/delete", {"memory_ids": [key], "approval_id": held["approval_id"]})
        assert status == 200 and receipt["deleted"] == [key] and receipt["versions_removed"] == 2
        status, log = call("GET", "/v1/memory/deletions")
        assert status == 200 and [(row["memory_id"], row["reason"]) for row in log["items"]] == [(key, "owner_request")]
        assert "PRIVATE_SYNTHETIC_" not in json.dumps((receipt, log, world.lines))
    finally:
        world.close()


def test_signed_deletion_history_only_reports_completed_cleanup_even_after_restart(tmp_path):
    from kit.db import connect
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    reader = connect(core.config.data_dir / "memory.db", core.config.memory_key)
    try:
        call = _api(world, core)
        item = call("POST", "/v1/memory/remember", {"text": "synthetic memory held by a reader"}, status=201)
        task = item["memory_id"]
        reader.execute("BEGIN")
        assert reader.execute("SELECT text FROM memories WHERE memory_id=?", (task,)).fetchone()[0] == item["text"]
        assert erase_approved(call, {"memory_ids": [task]}, status=504)["code"] == "timeout"
        assert call("GET", "/v1/memory/deletions", status=504)["code"] == "timeout"
        core.close()
        core = world.build()
        call = _api(world, core)
        assert call("GET", "/v1/memory/deletions", status=504)["code"] == "timeout"
        reader.rollback()
        audit = call("GET", "/v1/memory/deletions")
        assert [(row["memory_id"], row["versions_removed"]) for row in audit["items"]] == [(task, 1)]
        assert item["text"] not in json.dumps(audit)
    finally:
        reader.close()
        world.close()


def test_current_ask_lookup_survives_correction_and_delete_across_restarts(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        route = "/v1/memory/search"
        lookup = {"query": "locker", "current_only": True}
        for blank in ("", "   "):
            assert call("POST", route, {"query": blank, "current_only": True}, status=400)["code"] == "invalid_request"
        old = call("POST", "/v1/memory/remember", {"text": "Synthetic locker color is blue"}, status=201)
        changed = call("POST", "/v1/memory/correct", {"memory_id": old["memory_id"], "expected_version": 1, "text": "Synthetic locker color is red"})
        assert changed["history"][0]["text"] == old["text"]
        assert core.close()
        core = world.build()
        call = _api(world, core)
        current = call("POST", route, lookup)
        assert [(r["text"], r["version"], r["history"], r["provenance"]["kind"]) for r in current["items"]] == [(changed["text"], 2, [], "owner_correction")]
        assert call("POST", route, {"query": "blue", "current_only": True})["items"] == []
        assert call("POST", route, {"query": "locker"})["items"][0]["history"][0]["text"] == old["text"]
        erase_approved(call, {"memory_ids": [old["memory_id"]]})
        assert core.close()
        core = world.build()
        assert _api(world, core)("POST", route, lookup)["items"] == []
    finally:
        world.close()


def test_stable_owner_topic_finds_only_the_new_value_across_restart_and_disappears_on_deletion(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        query = {"query": "toolbox combination", "current_only": True}
        original = call("POST", "/v1/memory/remember", {"topic": "Toolbox combination", "text": "Copper marker"}, status=201)
        changed = call("POST", "/v1/memory/correct", {"memory_id": original["memory_id"], "expected_version": 1, "text": "Silver marker"})
        assert changed["topic"] == "Toolbox combination" and changed["history"][0]["text"] == "Copper marker"
        assert core.close()
        core = world.build()
        call = _api(world, core)
        current = call("POST", "/v1/memory/search", query)["items"]
        assert [(row["text"], row["history"], row["topic"]) for row in current] == [("Silver marker", [], "Toolbox combination")]
        assert call("POST", "/v1/memory/search", {**query, "query": "copper"})["items"] == []
        erase_approved(call, {"memory_ids": [original["memory_id"]]})
        assert call("POST", "/v1/memory/search", query)["items"] == []
    finally:
        world.close()


def test_memory_additive_topic_column_preserves_pre_existing_version_one_store(tmp_path):
    from kit.db import connect

    path = tmp_path / "memory.db"
    previous = connect(path, KEY)
    previous.executescript(
        "CREATE TABLE memories (memory_id TEXT PRIMARY KEY, text TEXT NOT NULL, provenance TEXT NOT NULL,"
        "confidence TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, expires_at TEXT);"
        "PRAGMA user_version=1;"
    )
    previous.execute(
        "INSERT INTO memories VALUES (?,?,?,?,?,?,?,NULL)",
        ("mem-00000001", "Original saved text", '{"kind":"owner_statement"}', "confirmed", 1, "2026-01-01T10:00:00+00:00", "2026-01-01T10:00:00+00:00"),
    )
    previous.commit()
    previous.close()
    store = MemoryStore(path, KEY)
    try:
        old = store.get("mem-00000001")
        assert old["text"] == "Original saved text" and "topic" not in old
        made = store.remember("A new value", topic="Unrelated topic")
        assert store.search("unrelated")["items"] == [made]
    finally:
        store.close()


def test_current_only_does_not_load_prior_text_but_still_checks_prior_source_permissions(store, monkeypatch):
    made = store.remember(MARKER, source={"source_id": "doc-0001"}, topic="locker")
    store.correct(made["memory_id"], 1, FIXED)

    def not_used(_):
        pytest.fail("A current-only search must not load previous fact text")

    monkeypatch.setattr(store, "_history", not_used)
    result = store.search("locker", current_only=True)
    assert [(item["text"], item["history"]) for item in result["items"]] == [(FIXED, [])]
    monkeypatch.setattr(store, "_known_source", lambda _: False)
    assert store.search("locker", current_only=True) == {"items": [], "truncated": False}


def test_memory_that_expires_while_source_authority_is_checked_never_leaves_the_store(store, monkeypatch):
    expires = (store.clock() + timedelta(seconds=10)).isoformat()
    store.remember(MARKER, expires_at=expires, source={"source_id": "doc-0001"})

    def source_still_exists(_):
        store.clock.advance(10)
        return True

    monkeypatch.setattr(store, "_known_source", source_still_exists)
    assert store.search("locker", current_only=True) == {"items": [], "truncated": False}
    assert store.deletions()["items"][0]["reason"] == "expired"


def test_reviewed_expiry_refuses_to_overwrite_a_new_retention_choice(tmp_path):
    clock = Clock()
    memory = MemoryStore(tmp_path / "mem.db", None, clock)
    try:
        item = memory.remember("Owner-selected synthetic preference")
        identity = item["memory_id"]
        current = (clock() + timedelta(days=2)).isoformat()
        current_view = memory.set_expiry(identity, 1, current, reviewed={"expires_at": None})
        assert current_view["expires_at"] == current and current_view["version"] == 1
        with pytest.raises(CoreError, match="conflict"):
            memory.set_expiry(identity, 1, None, reviewed={"expires_at": None})
        assert memory.get(identity)["expires_at"] == current
        same = datetime.fromisoformat(current).astimezone(timezone(timedelta(hours=1))).isoformat()
        assert memory.set_expiry(identity, 1, None, reviewed={"expires_at": same})["expires_at"] is None
    finally:
        memory.close()


def test_signed_retention_edit_binds_the_value_reviewed_in_settings(tmp_path):
    from test_first_use_workflow import _api

    world = OpsWorld(tmp_path, memory_key=KEY + "mymemory")
    try:
        call = _api(world, world.build())
        created = call("POST", "/v1/memory/remember", {"text": "Synthetic owner preference"}, status=201)
        wanted = (world.clock() + timedelta(days=5)).isoformat()
        base = {"memory_id": created["memory_id"], "expected_version": created["version"], "reviewed_expiry": {"expires_at": None}}
        saved = call("POST", "/v1/memory/expiry", {**base, "expires_at": wanted})
        assert saved["expires_at"] == wanted
        denied = call("POST", "/v1/memory/expiry", {**base, "expires_at": None}, status=409)
        assert denied["code"] == "conflict" and "Synthetic owner preference" not in repr(denied)
    finally:
        world.close()


def test_exact_named_preview_does_not_read_other_fact_text_or_consume_their_result_slots(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    from atlas_core import memory

    world = MemoryWorld(tmp_path)
    try:
        call = _api(world, world.build())
        create, search = "/v1/memory/remember", "/v1/memory/search"
        wanted = call("POST", create, {"text": "The current checked value", "topic": "Toolbox combination"}, status=201)
        world.clock.advance(1)
        call("POST", create, {"text": "Toolbox combination in unrelated text", "topic": "A different fact"}, status=201)
        call("POST", create, {"text": "Toolbox combination in a longer topic", "topic": "Toolbox combination archive"}, status=201)
        monkeypatch.setattr(memory, "MAX_LISTED", 1)

        def never_match_fact(*_args):
            pytest.fail("the exact named lookup evaluated general fact text")

        monkeypatch.setattr(memory, "matches", never_match_fact)
        exact = {"query": "Toolbox  COMBINATION", "current_only": True, "exact_topic": True}
        found = call("POST", search, exact)
        assert [row["memory_id"] for row in found["items"]] == [wanted["memory_id"]] and not found["truncated"]
        assert found["items"][0]["history"] == []
        assert call("POST", search, {**exact, "current_only": False}, status=400)["code"] == "invalid_request"
        assert call("POST", search, {**exact, "source_id": "doc-0001"}, status=400)["code"] == "invalid_request"
    finally:
        world.close()


def test_signed_context_preview_ranks_current_owner_topics_without_reading_unrelated_facts(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    from atlas_core.memory import MemoryStore

    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        remember = "/v1/memory/remember"
        search = "/v1/memory/search"
        broad = call("POST", remember, {"topic": "packing list", "text": "Reusable checklist"}, status=201)
        specific = call("POST", remember, {"topic": "winter packing list", "text": "Original gloves"}, status=201)
        call("POST", remember, {"topic": "winter", "text": "Unrelated travel dates"}, status=201)
        call("POST", remember, {"topic": "not related", "text": "winter packing list"}, status=201)
        call("POST", "/v1/memory/correct", {"memory_id": specific["memory_id"], "expected_version": 1, "text": "Current gloves"})
        assert core.close()
        core = world.build()
        call = _api(world, core)
        active = MemoryStore._view
        observed = []

        def observe(self, row, *, include_history=True):
            observed.append(row["memory_id"])
            assert not include_history
            return active(self, row, include_history=include_history)

        monkeypatch.setattr(MemoryStore, "_view", observe)
        query = {"query": "Review my winter packing list, please?", "current_only": True, "context_preview": True}
        found = call("POST", search, query)
        assert [item["memory_id"] for item in found["items"]] == [specific["memory_id"], broad["memory_id"]]
        assert [item["text"] for item in found["items"]] == ["Current gloves", "Reusable checklist"]
        assert all(not item["history"] for item in found["items"])
        assert set(observed) == {specific["memory_id"], broad["memory_id"]}
        for wrong in (query | {"current_only": False}, query | {"exact_topic": True}, query | {"source_id": "doc-0001"}):
            call("POST", search, wrong, status=400)
        erase_approved(call, {"memory_ids": [specific["memory_id"]]})
        assert [item["memory_id"] for item in call("POST", search, query)["items"]] == [broad["memory_id"]]
    finally:
        world.close()


def test_context_preview_honours_prior_source_provenance_after_an_owner_correction(store, monkeypatch):
    now = store.remember("A noted date", source={"source_id": "doc-0001", "location": "line 1"}, topic="referral deadline")
    store.correct(now["memory_id"], now["version"], "Corrected date")
    query = "Review the referral deadline please"
    assert [item["text"] for item in store.context_preview(query)["items"]] == ["Corrected date"]
    monkeypatch.setattr(store, "_known_source", lambda _: False)
    assert store.context_preview(query) == {"items": [], "truncated": False}


def test_saved_context_uses_only_the_current_published_ask_turn_after_restart(tmp_path):
    from conftest import request
    from test_first_use_workflow import _api

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = MemoryWorld(tmp_path)
    (world.docs / "context-fixture.txt").write_text("The synthetic winter packing list is stored in the oak cabinet.")
    world.runtime.current = "context-fixture"
    world.runtime.scripts["context-fixture"] = {
        "mode": "honest_all",
        "lang": "en",
        "answer": "It is stored in the oak cabinet.",
        "quotes": ["oak cabinet"],
    }
    core = world.build()
    try:
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        call = _api(world, core)
        remember = "/v1/memory/remember"
        search = "/v1/memory/search"
        saved = call("POST", remember, {"topic": "winter packing list", "text": "Private first preference"}, status=201)
        call("POST", remember, {"topic": "other topic", "text": "Do not show unrelated private fact"}, status=201)
        question = "Where is the winter packing list?"
        created = call("POST", "/v1/tasks", request(scope=["documents"], objective=question), status=201)
        task = created["task_id"]
        selector = {"query": "", "task_id": task, "current_only": True, "context_preview": True}
        assert call("POST", search, selector)["items"] == []
        assert core.service.run(task)["state"] == "completed"
        assert "Private first preference" not in repr(call("GET", f"/v1/tasks/{task}/answer"))
        assert core.close()
        core = world.build()
        call = _api(world, core)
        [current] = call("POST", search, selector)["items"]
        assert current["text"] == "Private first preference" and not current["history"]
        call("POST", "/v1/memory/correct", {"memory_id": saved["memory_id"], "expected_version": 1, "text": "Private current preference"})
        [current] = call("POST", search, selector)["items"]
        assert current["text"] == "Private current preference" and not current["history"]
        call("POST", search, selector | {"query": "other topic"}, status=400)
        body = json.dumps(selector).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", search, body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", search, headers, body)).status == 403
        core.designation.withdraw("documents", "withdraw-context-task")
        assert call("POST", search, selector)["items"] == []
        assert "Private current preference" not in "\n".join(world.lines)
    finally:
        world.close()


def test_confirmed_saved_topic_prioritizes_only_already_permitted_sources_for_owner(tmp_path, monkeypatch):
    from dataclasses import replace

    from conftest import request
    from test_first_use_workflow import _api

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = MemoryWorld(tmp_path)
    for name in ("alpha", "beta"):
        (world.docs / f"{name}.txt").write_text(f"Winter packing list: review the {name} checklist.")
    world.runtime.current = "ranked"
    alpha = "Winter packing list: review the alpha checklist."
    beta_quote = "Winter packing list: review the beta checklist."
    world.runtime.scripts["ranked"] = {"mode": "honest_all", "lang": "en", "answer": f"{alpha} {beta_quote}", "quotes": [alpha, beta_quote]}
    core = world.build()
    try:
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        ids = {core.indexes["documents"].get(s).text: s for s in index.fingerprints()}
        beta = next(s for text, s in ids.items() if "beta checklist" in text)
        call = _api(world, core)
        saved = call("POST", "/v1/memory/remember", {"topic": "winter packing list", "text": "Private memory text", "source": {"source_id": beta}}, status=201)
        retrieve = core.service._retrieval.fetch

        def ordinary_first(*args, **kwargs):
            result = retrieve(*args, **kwargs)
            assert len({p["evidence"]["source_id"] for p in result.passages}) >= 2
            return replace(result, passages=sorted(result.passages, key=lambda p: p["evidence"]["source_id"] == beta))

        contexts = []
        complete = world.runtime.complete

        def capture(model, context, limit, should_stop):
            contexts.append(context)
            return complete(model, context, limit, should_stop)

        monkeypatch.setattr(core.service._retrieval, "fetch", ordinary_first)
        monkeypatch.setattr(world.runtime, "complete", capture)
        objective = "Where is the winter packing list?"

        def owner_ask(key):
            task = call("POST", "/v1/tasks", request(scope=["documents"], objective=objective, key=key), status=201)["task_id"]
            assert core.service.run(task)["state"] == "completed"

        owner_ask("owner-ranks-memory")
        assert contexts[-1].passages[0]["evidence"]["source_id"] == beta
        assert "Private memory text" not in repr(contexts[-1])
        payload = json.dumps(request(scope=["documents"], objective=objective, key="phone-does-not-rank")).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", "/v1/tasks", payload, world.clock(), version="1.1")
        response = core.api.handle(Request("POST", "/v1/tasks", headers, payload))
        assert response.status == 201
        assert core.service.run(json.loads(response.body)["task_id"])["state"] == "completed"
        assert contexts[-1].passages[0]["evidence"]["source_id"] != beta
        call("POST", "/v1/memory/correct", {"memory_id": saved["memory_id"], "expected_version": 1, "text": "Changed source meaning"})
        owner_ask("owner-after-correction")
        assert contexts[-1].passages[0]["evidence"]["source_id"] != beta
    finally:
        world.close()


def test_task_context_accepts_long_questions_but_never_forms_a_topic_across_lines(store):
    safer = store.remember("A relevant current item", topic="winter packing list")
    store.remember("An unrelated combined item", topic="second line")
    prompt = ("An unrelated sentence. " * 12) + "\nCheck the winter packing list.\nThis is the second\nline."
    assert [item["memory_id"] for item in store.context_preview(prompt, accepted_task=True)["items"]] == [safer["memory_id"]]
    with pytest.raises(CoreError):
        store.context_preview(prompt)


def test_operating_context_categories_are_private_filterable_and_survive_correction_and_restart(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        remember, search = "/v1/memory/remember", "/v1/memory/search"
        categories = ("preference", "goal", "priority", "commitment", "life_context")
        saved = {}
        for category in categories:
            saved[category] = call("POST", remember, {"text": "Synthetic " + category, "topic": "packing list", "category": category}, status=201)
        call("POST", remember, {"text": "Uncategorized fixture"}, status=201)
        assert "category" not in next(item for item in call("POST", search, {"query": "Uncategorized"})["items"])
        call("POST", remember, {"text": "Do not store", "category": "unexpected"}, status=400)
        assert core.close()
        core = world.build()
        call = _api(world, core)
        for category in categories:
            [item] = call("POST", search, {"query": "", "category": category})["items"]
            assert item["memory_id"] == saved[category]["memory_id"] and item["category"] == category
        goal = saved["goal"]
        updated = call("POST", "/v1/memory/correct", {"memory_id": goal["memory_id"], "expected_version": 1, "text": "Synthetic current goal"})
        assert updated["category"] == "goal"
        due = (world.clock() + timedelta(seconds=15)).isoformat()
        call("POST", "/v1/memory/expiry", {"memory_id": goal["memory_id"], "expected_version": updated["version"], "expires_at": due})
        world.clock.advance(16)
        assert call("POST", search, {"query": "", "category": "goal"})["items"] == []
        call("POST", search, {"query": "packing list", "current_only": True, "category": "priority"}, status=400)
    finally:
        world.close()


def test_source_bound_save_rolls_back_if_authority_changes_before_commit(tmp_path):
    binding = iter([("grant-a", "f" * 64), ("grant-b", "f" * 64)])
    s = MemoryStore(tmp_path / "atomic-memory.db", KEY, Clock(), source_binding=lambda _: next(binding))
    try:
        with pytest.raises(CoreError, match="not_found"):
            s.remember(MARKER, source={"source_id": "doc-0001"})
        assert s.search("")["items"] == []
        assert not s._conn.in_transaction
    finally:
        s.close()


def test_delete_rolls_back_all_rows_and_receipt_if_the_owner_loses_access_before_commit(store):
    row = store.remember(MARKER)
    store.correct(row["memory_id"], 1, FIXED)
    calls = iter((True, True, False))
    with pytest.raises(CoreError, match="forbidden"):
        store.delete([row["memory_id"]], owner_active=lambda: next(calls))
    saved = store.get(row["memory_id"])
    assert saved["text"] == FIXED and saved["history"][0]["text"] == MARKER
    assert store.deletions()["items"] == [] and not store._conn.in_transaction


def test_a_revoked_owner_never_receives_inflight_private_memory_values(tmp_path, monkeypatch):
    from test_first_use_workflow import CLIENT, _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        call("POST", "/v1/memory/remember", {"text": MARKER}, status=201)
        search = core.memory.search

        def revoke_after_read(*args, **kwargs):
            result = search(*args, **kwargs)
            assert result["items"][0]["text"] == MARKER
            core.clients.revoke(CLIENT)
            return result

        monkeypatch.setattr(core.memory, "search", revoke_after_read)
        result = call("POST", "/v1/memory/search", {"query": ""}, status=403)
        assert result["code"] == "forbidden" and MARKER not in json.dumps(result)
    finally:
        world.close()


def test_shutdown_during_the_reviewed_source_lookup_keeps_the_memory_and_no_deletion_receipt(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        source = sorted(index.fingerprints())[0]
        record = call("POST", "/v1/memory/remember", {"text": MARKER, "source": {"source_id": source}}, status=201)
        review = core.memory.privacy_matches(source)
        memory_ids = review["memory_ids"]
        assert memory_ids == [record["memory_id"]]
        preview = core.memory.privacy_matches

        def shut_down_during_review(source_id):
            checked = preview(source_id)
            core.api.begin_shutdown()
            return checked

        monkeypatch.setattr(core.memory, "privacy_matches", shut_down_during_review)
        payload = {"memory_ids": memory_ids, "review": {"source_id": source, "snapshot": review["snapshot"]}}
        result = erase_approved(call, payload, status=403)
        assert result["code"] == "forbidden" and MARKER not in json.dumps(result)
        assert core.memory.get(record["memory_id"])["text"] == MARKER
        assert core.memory.deletions()["items"] == []
    finally:
        world.close()


def test_settings_memory_can_page_every_match_and_rejects_a_stale_or_changed_cursor(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    from atlas_core import memory

    monkeypatch.setattr(memory, "SETTINGS_PAGE_SIZE", 2)
    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        records = [call("POST", "/v1/memory/remember", {"text": f"packing fixture {i}", "category": "preference"}, status=201) for i in range(5)]
        call("POST", "/v1/memory/remember", {"text": "packing fixture outside category", "category": "priority"}, status=201)
        route = "/v1/memory/search"
        filters = {"query": "packing", "settings_page": True, "category": "preference"}
        first = call("POST", route, filters)
        cursor = first["next_cursor"]
        assert first["truncated"] is True and len(first["items"]) == 2
        second = call("POST", route, filters | {"cursor": cursor})
        assert second["truncated"] is True and len(second["items"]) == 2
        third = call("POST", route, filters | {"cursor": second["next_cursor"]})
        assert third["truncated"] is False and "next_cursor" not in third and len(third["items"]) == 1
        found = [item["memory_id"] for page in (first, second, third) for item in page["items"]]
        assert set(found) == {item["memory_id"] for item in records} and len(found) == len(set(found))
        assert call("POST", route, filters | {"cursor": cursor, "query": "different"}, status=409)["code"] == "conflict"
        assert call("POST", route, filters | {"cursor": cursor, "category": "priority"}, status=409)["code"] == "conflict"
        assert call("POST", route, filters | {"cursor": cursor, "current_only": True}, status=400)["code"] == "invalid_request"
        assert call("POST", route, {"query": "packing", "cursor": cursor}, status=400)["code"] == "invalid_request"
        tampered = cursor[:-1] + ("0" if cursor[-1] != "0" else "1")
        assert call("POST", route, filters | {"cursor": tampered}, status=409)["code"] == "conflict"
        edited = records[-1]
        call("POST", "/v1/memory/correct", {"memory_id": edited["memory_id"], "expected_version": 1, "text": "packing updated"})
        assert call("POST", route, filters | {"cursor": cursor}, status=409)["code"] == "conflict"
        fresh = call("POST", route, filters)["next_cursor"]
        assert core.close()
        core = world.build()
        assert _api(world, core)("POST", route, filters | {"cursor": fresh}, status=409)["code"] == "conflict"
    finally:
        world.close()


def test_settings_page_cursor_is_refused_when_the_facts_source_grant_ends(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    from atlas_core import memory

    monkeypatch.setattr(memory, "SETTINGS_PAGE_SIZE", 1)
    world = MemoryWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        call("POST", "/v1/memory/remember", {"text": "table empty review marker"}, status=201)
        world.clock.advance(60)
        source = sorted(index.fingerprints())[0]
        made = call("POST", "/v1/memory/remember", {"text": "table source review marker", "source": {"source_id": source}}, status=201)
        route, filters = "/v1/memory/search", {"query": "table", "settings_page": True}
        first = call("POST", route, filters)
        assert [item["memory_id"] for item in first["items"]] == [made["memory_id"]]
        core.designation.withdraw("documents", "memory-page-anchor-revocation")
        denied = call("POST", route, filters | {"cursor": first["next_cursor"]}, status=409)
        assert denied["code"] == "conflict" and "source review marker" not in repr(denied)
        fresh = call("POST", route, filters)
        assert fresh["truncated"] is False
        assert [item["text"] for item in fresh["items"]] == ["table empty review marker"]
    finally:
        world.close()


def test_repeated_source_privacy_reviews_delete_only_the_approved_batch_and_preserve_the_original(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    source_file = world.docs / "exact-privacy-source.txt"
    source_file.write_text("Synthetic topaz privacy statement.")
    before = source_file.read_bytes()
    core = world.build()
    try:
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        call = _api(world, core)
        found = call("POST", "/v1/library/search", {"query": "topaz privacy", "scope": ["documents"]})["results"]
        (source,) = [row["source_id"] for row in found if "Synthetic topaz" in row["excerpt"]]
        for position in range(102):
            call("POST", "/v1/memory/remember", {"text": f"Synthetic marker {position}", "source": {"source_id": source}}, status=201)
        first = call("POST", "/v1/memory/privacy-preview", {"source_id": source})
        assert first["truncated"] is True and len(first["memory_ids"]) == 100
        assert "Synthetic marker" not in repr(first)

        def erase(review, *, status=200):
            body = {"memory_ids": review["memory_ids"], "review": {"source_id": source, "snapshot": review["snapshot"]}}
            return erase_approved(call, body, status=status)

        assert set(erase(first)["deleted"]) == set(first["memory_ids"])
        assert erase(first, status=409)["code"] == "conflict"
        remaining = call("POST", "/v1/memory/privacy-preview", {"source_id": source})
        assert len(remaining["memory_ids"]) == 2 and not remaining["truncated"] and remaining["snapshot"] != first["snapshot"]
        assert not set(first["memory_ids"]) & set(remaining["memory_ids"])
        assert set(erase(remaining)["deleted"]) == set(remaining["memory_ids"])
        assert call("POST", "/v1/memory/privacy-preview", {"source_id": source})["memory_ids"] == []
        assert source_file.read_bytes() == before
    finally:
        world.close()
