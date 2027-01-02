"""Hot-path regressions (performance review items 1 to 6 and 9): each test pins a cost that was measured, and the behaviour it must keep.
Synthetic data only, temporary folders and databases."""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest
from conftest import KEY, Clock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_core import documents as documents_module
from atlas_core import memory as memory_module
from atlas_core import photo_folder
from atlas_core.access import AllowAll
from atlas_core.documents import DocumentIndex, _file_version, source_id_for
from atlas_core.memory import MemoryStore
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore


def _statements(conn: sqlite3.Connection, action) -> tuple[list[str], object]:
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    try:
        result = action()
    finally:
        conn.set_trace_callback(None)
    return seen, result


# ---- item 1: attaching one photo reads only that file ----------------------------------------------------------------------------------------------
def _photo_folder(tmp_path: Path, count: int) -> Path:
    folder = tmp_path / "photos"
    folder.mkdir()
    for i in range(count):
        path = folder / f"img{i:03d}.jpg"
        path.write_bytes(b"synthetic")
        os.utime(path, (1_700_000_000 + i, 1_700_000_000 + i))
    return folder


def test_one_photo_is_found_by_its_record_id_with_only_that_file_read(tmp_path, monkeypatch):
    folder = _photo_folder(tmp_path, 30)
    wanted = sorted(folder.iterdir())[7]
    rid = "ph" + __import__("hashlib").sha256(wanted.relative_to(folder).as_posix().encode()).hexdigest()[:40]
    everything = {entry.record.record_id: entry for entry in photo_folder.read_entries(folder)}
    opened: list[Path] = []
    real = photo_folder._capture_time
    monkeypatch.setattr(photo_folder, "_capture_time", lambda path: (opened.append(path), real(path))[1])
    found = photo_folder.find_entry(folder, lambda record_id: record_id == rid)
    assert found is not None and found.path == wanted
    assert found.record == everything[rid].record and found.stat_key == everything[rid].stat_key  # the same entry the full read gives
    assert opened == [wanted]  # one EXIF read, not one per photo in the folder (the full read opened all 30)
    assert photo_folder.find_entry(folder, lambda record_id: False) is None
    assert photo_folder.find_entry(tmp_path / "missing", lambda record_id: True) is None


def test_a_hidden_photo_is_never_found(tmp_path):
    folder = _photo_folder(tmp_path, 2)
    (folder / ".trash").mkdir()
    hidden = folder / ".trash" / "secret.jpg"
    hidden.write_bytes(b"synthetic")
    rid = "ph" + __import__("hashlib").sha256(b".trash/secret.jpg").hexdigest()[:40]
    assert photo_folder.find_entry(folder, lambda record_id: record_id == rid) is None


# ---- items 2 and 4: document hashes and coverage are computed once, and stay correct after a change --------------------------------------------
KEY_DOCS = "0123456789abcdef" * 4


def _docs(tmp_path: Path, count: int) -> tuple[Path, DocumentIndex]:
    root = tmp_path / "docs"
    root.mkdir()
    for i in range(count):
        (root / f"doc{i:03d}.txt").write_text(f"synthetic contract clause {i} payment terms. unique{i}token " * 20, encoding="utf-8")
    index = DocumentIndex(tmp_path / "index.db", KEY_DOCS, root, "documents", access=AllowAll())
    index.scan()
    for _ in range(100):
        if index.run(20)["pending"] == 0:
            break
    return root, index


def test_repeated_searches_read_no_unchanged_document_and_a_citation_hashes_it_once(tmp_path):
    _root, index = _docs(tmp_path, 12)
    reads: list[str] = []
    real_read = index.scanner.read
    index.scanner.read = lambda rel: (reads.append(rel), real_read(rel))[1]
    first = list(index.search("documents", "unique3token"))
    for _ in range(5):
        assert list(index.search("documents", "unique3token")) == first
    assert reads == []  # an unchanged file (same stat identity) is searched from the index without reading it
    source_id = source_id_for("doc003.txt")
    for _ in range(5):
        assert index.get(source_id) is not None
    assert reads == ["doc003.txt"]  # what an answer cites is compared byte for byte, and that hash is reused while the file is unchanged
    index.scanner.read = real_read


def test_a_rewritten_document_is_still_detected_after_a_cached_hash(tmp_path):
    root, index = _docs(tmp_path, 3)
    assert list(index.search("documents", "unique1token"))
    target = root / "doc001.txt"
    same_size = target.read_text(encoding="utf-8").replace("unique1token", "unique9token")  # same length, different bytes
    target.write_text(same_size, encoding="utf-8")
    later = target.stat().st_mtime + 30
    os.utime(target, (later, later))  # a later modification time, so a stat sees the change
    assert list(index.search("documents", "unique1token")) == []  # fails closed: the changed bytes are not served


def test_the_hash_cache_is_keyed_by_path_size_and_times(tmp_path):
    _root, index = _docs(tmp_path, 2)
    before = index.scanner.stat_file("doc000.txt")
    digest = index._content_sha("doc000.txt")
    assert index._hash_cache[("doc000.txt", _file_version(before))] == digest
    assert index._content_sha("doc000.txt") == digest


def test_coverage_is_served_from_cache_until_the_index_changes(tmp_path):
    root, index = _docs(tmp_path, 4)
    first = index.coverage()
    statements, again = _statements(index._conn, index.coverage)
    assert statements == [] and again == first  # a repeated query runs no SQL
    (root / "late.txt").write_text("late arrival", encoding="utf-8")
    index.scan()  # a write on this connection invalidates the cache
    statements, changed = _statements(index._conn, index.coverage)
    assert statements and changed["total"] == first["total"] + 1


def test_a_status_write_that_keeps_the_generation_still_invalidates_coverage(tmp_path):
    _root, index = _docs(tmp_path, 3)
    before = index.coverage()
    with index._lock:
        index._conn.execute("UPDATE docs SET status='failed', reason='unsupported_format' WHERE rel_path='doc000.txt'")
    after = index.coverage()
    assert after["failed"] == before["failed"] + 1 and after["searched"] == before["searched"] - 1


# ---- item 3: the cited document is the Core's recorded path, not a walk of the folder -----------------------------------------------------------
def test_a_citation_is_read_from_the_path_the_core_records(tmp_path, monkeypatch):
    import atlas_chat_web
    from atlas_source_web import REVEAL

    folder = tmp_path / "docs"
    folder.mkdir()
    for i in range(50):
        (folder / f"note{i:03d}.txt").write_text("filler", encoding="utf-8")
    target = folder / "note007.txt"
    target.write_text("Invoice 42 is due on 2027-01-10.", encoding="utf-8")
    evidence = {"source_id": source_id_for("note007.txt"), "source_type": "documents", "version_sha256": "v1", "span": {"start": 0, "end": 5}}
    calls: list[tuple[str, dict]] = []

    class Link:
        def post(self, path, body):
            calls.append((path, body))
            return {"path": str(target)}

    def no_walk(self, *args, **kwargs):
        raise AssertionError("the folder must not be walked for a citation")

    monkeypatch.setattr(Path, "rglob", no_walk)
    found = atlas_chat_web._document_source(Link(), folder, "task-1", 2, evidence)
    assert found is not None and found[1] == "note007.txt" and found[0].text.startswith("Invoice 42")
    assert calls == [(REVEAL, {"task_id": "task-1", "citation_index": 2, "expected_version": "v1"})]


def test_a_recorded_path_outside_the_folder_or_with_another_id_is_refused(tmp_path):
    import atlas_chat_web

    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.txt").write_text("Invoice due 2027-01-10", encoding="utf-8")
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("Invoice due 2027-01-10", encoding="utf-8")
    evidence = {"source_id": source_id_for("a.txt"), "source_type": "documents", "version_sha256": "v", "span": {"start": 0, "end": 1}}

    class Gives:
        def __init__(self, path):
            self.path = path

        def post(self, path, body):
            return {"path": str(self.path)}

    assert atlas_chat_web._document_source(Gives(outside), folder, "t", 0, evidence) is None
    assert atlas_chat_web._document_source(Gives(folder / "a.txt"), folder, "t", 0, {**evidence, "source_id": source_id_for("b.txt")}) is None
    assert atlas_chat_web._document_source(type("Refuses", (), {"post": lambda self, p, b: None})(), folder, "t", 0, evidence) is None


# ---- item 5: the change feed is one statement --------------------------------------------------------------------------------------------------
def test_changes_since_is_one_query_and_reports_each_record_as_before(tmp_path):
    store = RecordStore(tmp_path / "rs.db", KEY + "x", frozenset({"notes"}))
    store.create(Record("n1", "notes", "2026-10-18T00:00:00+00:00", "One", {"text": "a"}))
    mark = store.latest_seq()
    store.update("n1", 1, fields={"text": "b"})  # changed since the mark
    store.create(Record("n2", "notes", "2026-10-18T00:00:00+00:00", "Two", {"text": "c"}))  # new since the mark
    store.create(Record("n3", "notes", "2026-10-18T00:00:00+00:00", "Three", {"text": "d"}))
    store.delete("n3", 1)  # created and removed since the mark: existed at neither point
    statements, changes = _statements(store._conn, lambda: store.changes_since(mark))
    assert len(statements) == 1
    by_id = {change["id"]: change for change in changes}
    assert by_id["n1"]["existed"] and by_id["n1"]["exists"] and not by_id["n1"]["same"]
    assert by_id["n2"]["existed"] is False and by_id["n2"]["exists"] is True
    assert by_id["n3"]["existed"] is False and by_id["n3"]["exists"] is False
    assert [change["id"] for change in changes] == sorted(by_id)  # ordered by record id, as before
    store.close()


# ---- item 6: the provenance of many memories is read in a fixed number of statements ----------------------------------------------------------
def _memories(path: Path, count: int) -> MemoryStore:
    clock = Clock()
    store = MemoryStore(path, KEY, clock, known_source=lambda source_id: True)
    store.clock = clock
    for i in range(count):
        made = store.remember(f"synthetic locker code {i} dentist", topic=f"locker {i} dentist", category="preference" if i % 2 else "goal")
        if i % 3 == 0:
            store.correct(made["memory_id"], 1, f"synthetic locker code {i} corrected dentist")  # an earlier version exists for some
    return store


def test_memory_search_and_recall_issue_a_fixed_number_of_statements(tmp_path):
    small = _memories(tmp_path / "small.db", 5)
    large = _memories(tmp_path / "large.db", 60)
    small_stmts, small_out = _statements(small._conn, lambda: small.search("dentist", current_only=True))
    large_stmts, large_out = _statements(large._conn, lambda: large.search("dentist", current_only=True))
    assert len(large_out["items"]) == 60 and len(small_out["items"]) == 5
    assert len(large_stmts) == len(small_stmts) <= 6  # not one provenance query per matching memory
    small_rel, _ = _statements(small._conn, lambda: small.relevant_facts("locker dentist"))
    large_rel, _ = _statements(large._conn, lambda: large.relevant_facts("locker dentist"))
    assert len(large_rel) == len(small_rel) <= 6
    small.close()
    large.close()


def test_memory_recall_keeps_the_corrected_value_only(tmp_path):
    store = _memories(tmp_path / "one.db", 4)
    texts = sorted(item["text"] for item in store.search("dentist", current_only=True)["items"])
    assert texts == sorted(
        [
            "synthetic locker code 0 corrected dentist",
            "synthetic locker code 1 dentist",
            "synthetic locker code 2 dentist",
            "synthetic locker code 3 corrected dentist",
        ]
    )
    assert all(item["history"] == [] for item in store.search("dentist", current_only=True)["items"])  # no earlier text is read for recall
    store.close()


# ---- item 9: the hot queries use an index, not a full scan -------------------------------------------------------------------------------------
def _plan(conn: sqlite3.Connection, sql: str, args: list) -> list[str]:
    return [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, args)]


@pytest.fixture
def schemas():
    conn = sqlite3.connect(":memory:")
    conn.executescript(memory_module._SCHEMA)
    conn.executescript(documents_module._SCHEMA)
    conn.executescript(documents_module.POSTINGS_DDL)
    yield conn
    conn.close()


def test_the_reconcile_scan_uses_the_seen_generation_index(schemas):
    plan = _plan(schemas, "SELECT rel_path FROM docs WHERE seen_gen < ?", [1])
    assert not any(step.startswith("SCAN docs") for step in plan), plan


def test_the_expiry_sweep_uses_an_index(schemas):
    plan = _plan(schemas, "SELECT memory_id, expires_at FROM memories WHERE expires_at IS NOT NULL", [])
    assert not any(step.startswith("SCAN memories") for step in plan), plan


def test_the_memory_listing_order_uses_the_updated_index(schemas):
    plan = _plan(schemas, "SELECT * FROM memories ORDER BY updated_at DESC, memory_id", [])
    assert not any("TEMP B-TREE" in step for step in plan), plan
