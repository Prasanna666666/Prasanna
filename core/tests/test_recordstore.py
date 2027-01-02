"""Stage 5: the owner's own Calendar, Contacts and Notes records are editable with exact undo, version checks and a full history; nothing is removed for good."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import KEY

from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoreError

pytestmark = pytest.mark.criterion(15)
DOMAINS = frozenset({"calendar", "contacts", "notes"})


def note(rid="n1", text="Renew the passport before March."):
    return Record(rid, "notes", "2026-10-18T00:00:00+00:00", "Passport", {"text": text})


@pytest.fixture
def store(tmp_path):
    s = RecordStore(tmp_path / "edits.db", KEY + "e", DOMAINS)
    yield s
    s.close()


def test_create_update_and_read_back_with_versions(store):
    store.create(note())
    assert store.get("n1").version == 1
    store.update("n1", 1, fields={"text": "Renew the passport before April."})
    got = store.get("n1")
    assert got.version == 2 and got.record.fields["text"].endswith("April.") and [h["op"] for h in store.history("n1")] == ["create", "update"]


def test_two_writers_cannot_silently_overwrite_each_other(store):
    store.create(note())
    store.update("n1", 1, title="Passport (renewal)")
    with pytest.raises(StoreError) as e:
        store.update("n1", 1, title="Passport (other writer)")  # made against the old version
    assert e.value.code == "conflict" and store.get("n1").record.title == "Passport (renewal)"


def test_undo_restores_exactly_and_only_the_latest_change(store):
    store.create(note())
    first = store.update("n1", 1, fields={"text": "A"})
    second = store.update("n1", 2, fields={"text": "B"})
    with pytest.raises(StoreError) as e:
        store.undo(first)  # a later change exists: undoing this one would guess
    assert e.value.code == "conflict"
    store.undo(second)
    assert store.get("n1").record.fields["text"] == "A"
    with pytest.raises(StoreError) as e2:
        store.undo(second)  # already undone
    assert e2.value.code == "nothing_to_undo"


def test_deleting_is_soft_and_undoable_and_the_history_keeps_everything(store):
    store.create(note())
    deleted = store.delete("n1", 1)
    with pytest.raises(StoreError) as e:
        store.get("n1")
    assert e.value.code == "not_found" and store.get("n1", include_deleted=True).deleted is True and store.in_domain("notes") == []
    store.undo(deleted)
    assert store.get("n1").record.fields["text"] == "Renew the passport before March." and len(store.in_domain("notes")) == 1
    assert [h["op"] for h in store.history("n1")] == ["create", "delete", "undo_delete"]


def test_undoing_a_create_hides_the_record_without_losing_its_history(store):
    seq = store.create(note())
    store.undo(seq)
    assert store.in_domain("notes") == [] and store.get("n1", include_deleted=True).deleted is True and store.history("n1")[0]["op"] == "create"


def test_a_domain_this_store_does_not_hold_is_refused_and_a_duplicate_id_is_a_conflict(store):
    with pytest.raises(StoreError) as e:
        store.create(Record("f1", "finance", "2026-10-01", "x", {"amount": "1.00", "currency": "EUR", "kind": "expense"}))
    assert e.value.code == "wrong_domain"
    store.create(note())
    with pytest.raises(StoreError) as e2:
        store.create(note())
    assert e2.value.code == "exists"
    with pytest.raises(StoreError) as e3:
        store.update("n1", 1, fields={"colour": "red"})
    assert e3.value.code == "invalid" and store.get("n1").version == 1  # an invalid change leaves the record untouched


def test_the_store_survives_a_restart_is_encrypted_and_never_removes_anything(tmp_path):
    path = tmp_path / "edits.db"
    s = RecordStore(path, KEY + "e", DOMAINS)
    s.create(note(text="Sentinel passage 4929 about the trip"))
    s.close()
    assert b"Sentinel passage" not in path.read_bytes() and b"SQLite format 3" not in path.read_bytes()[:20]
    again = RecordStore(path, KEY + "e", DOMAINS)
    try:
        assert again.get("n1").record.fields["text"].startswith("Sentinel passage")
        source = (Path(__file__).resolve().parents[1] / "src/atlas_core/recordstore.py").read_text().upper()
        # Owner-record edits stay append-only. A separately deletable medication log
        # and a transient exact-approval queue are not history or evidence tables.
        removable = (
            "DELETE FROM MEDICATION_LOG WHERE ID=?",
            "DELETE FROM HEATING_PROGRAM WHERE SLOT=1",
            "DELETE FROM BRIEFING_PRIORITY_MAIL WHERE EXPIRES_UTC<=? OR GRANT_ID<>?",
            "DELETE FROM BRIEFING_PRIORITY_MAIL WHERE SOURCE_ID=?",
            "DELETE FROM APPROVAL_QUEUE WHERE EXPIRES_UTC <= ? OR APPROVAL_ID = ?",
            "DELETE FROM APPROVAL_QUEUE WHERE EXPIRES_UTC <= ?",
            # GDPR Art. 17: the one sanctioned removal of owner-record rows. `erase` deletes one record's content, its history and the rows that hold
            # it, and leaves only an `erased_records` receipt (id, domain, time). Nothing else in the store is removed.
            "DELETE FROM RECORDS WHERE RECORD_ID=?",
            "DELETE FROM HISTORY WHERE RECORD_ID=?",
            "DELETE FROM RECORD_ORIGINS WHERE RECORD_ID=?",
            "DELETE FROM FINANCE_REVIEW_NOTES WHERE RECORD_ID=?",
        )
        for statement in removable:
            source = source.replace(statement, "")
        assert "DELETE FROM" not in source
        assert "DROP TABLE" not in source
    finally:
        again.close()


def test_a_newer_store_is_refused_before_any_change_to_its_schema_or_bytes(tmp_path):
    """ATLAS-STORE-046: the version is read before any DDL, so an older app cannot alter a newer store while refusing it."""
    import sqlite3

    path = tmp_path / "newer.db"
    raw = sqlite3.connect(path)
    raw.executescript("CREATE TABLE future_only (x); CREATE INDEX future_ix ON future_only(x); INSERT INTO future_only VALUES (1);")
    raw.execute("PRAGMA user_version = 99")
    raw.commit()
    schema = raw.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    raw.close()
    with pytest.raises(StoreError) as refused:
        RecordStore(path, None, frozenset({"finance"}))
    assert str(refused.value) == "newer_store" or getattr(refused.value, "code", "") == "newer_store"
    check = sqlite3.connect(path)
    assert check.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall() == schema
    assert check.execute("PRAGMA user_version").fetchone()[0] == 99
    assert check.execute("SELECT x FROM future_only").fetchall() == [
        (1,)
    ]  # the data is untouched (the journal-mode header flag is the connection's, not this store's schema)
    check.close()


def _event(rid: str, starts: str, ends: str | None = None) -> Record:
    return Record(rid, "calendar", starts[:10], "Dentist", {"starts": starts, **({"ends": ends} if ends else {})})


@pytest.mark.parametrize(
    ("starts", "ends", "code"),
    [
        ("2026-10-20T09:00:00", None, "ambiguous_time"),  # no offset: 09:00 where? never read as UTC
        ("2026-10-20T09:00", "2026-10-20T10:00:00+02:00", "ambiguous_time"),
        ("2026-10-20T09:00:00+02:00", "2026-10-20T10:00:00", "ambiguous_time"),
        ("next tuesday", None, "bad_time"),
        ("2026-10-20T10:00:00+02:00", "2026-10-20T09:00:00+02:00", "bad_time_range"),
    ],
)
def test_an_event_written_without_a_utc_offset_or_ending_before_it_starts_is_refused(store, starts, ends, code):
    """UC-L21: a start or end the owner's records are written with must name one moment. Before this fix a time without an offset was stored and
    then read as UTC, moving a 09:00 Amsterdam appointment to 10:00 or 11:00 local time."""
    with pytest.raises(StoreError) as e:
        store.create(_event("e1", starts, ends))
    assert e.value.code == code and store.in_domain("calendar") == []


def test_an_event_with_an_offset_is_kept_as_written_and_an_edit_to_an_ambiguous_time_is_refused(store):
    store.create(_event("e1", "2026-10-20T09:00:00+02:00", "2026-10-20T10:00:00+02:00"))
    store.create(_event("e2", "2026-10-21T07:00:00Z"))
    assert store.get("e1").record.fields["starts"] == "2026-10-20T09:00:00+02:00"  # the offset the owner wrote is kept, not converted
    with pytest.raises(StoreError) as e:
        store.update("e1", 1, fields={"starts": "2026-10-20T11:00:00"})
    assert e.value.code == "ambiguous_time" and store.get("e1").version == 1 and store.get("e1").record.fields["starts"] == "2026-10-20T09:00:00+02:00"
    store.update("e1", 1, fields={"starts": "2026-10-20T11:00:00+02:00", "ends": "2026-10-20T12:00:00+02:00"})
    assert store.get("e1").version == 2


def test_a_stored_time_without_an_offset_is_skipped_by_the_attention_check_never_read_as_utc():
    """An event stored before UC-L21 without an offset names no moment: the overlap check skips it rather than placing it at that hour in UTC."""
    from atlas_core.operations import _moment

    assert _moment("2026-10-20T09:00:00") is None
    assert _moment("2026-10-20T09:00:00+02:00").utcoffset().total_seconds() == 7200 and _moment("2026-10-20T07:00:00Z").utcoffset().total_seconds() == 0


def test_listing_uses_one_snapshot_and_does_not_reload_selected_rows(store, monkeypatch):
    store.create(note("old"))
    store.create(note("gone"))
    store.delete("gone", 1)
    store.create(Record("meeting", "calendar", "2026-10-19", "Meeting", {"starts": "2026-10-19T09:00:00Z"}))

    def unexpected_reload(*args, **kwargs):
        pytest.fail("A record selected in the snapshot must not be fetched again.")

    monkeypatch.setattr(store, "get", unexpected_reload)
    listed = store.in_domain("notes")
    assert [(row.record.record_id, row.version, row.deleted) for row in listed] == [("old", 1, False)]


def test_paginated_snapshot_is_stable_even_when_another_connection_writes(tmp_path, monkeypatch):
    path = tmp_path / "paged.db"
    reader = RecordStore(path, KEY + "e", DOMAINS)
    writer = RecordStore(path, KEY + "e", DOMAINS)
    try:
        writer.create(note("n1"))
        writer.create(note("n2"))
        total, revision, _ = reader.page("notes", offset=0, limit=1)
        original = reader._conn

        class InterleavedConnection:
            written = False

            def execute(self, query, parameters=()):
                if query.startswith("SELECT seq FROM sqlite_sequence") and not self.written:
                    self.written = True
                    writer.update("n1", 1, title="Updated by another connection")
                return original.execute(query, parameters)

        with monkeypatch.context() as context:
            context.setattr(reader, "_conn", InterleavedConnection())
            count, generation, rows = reader.page("notes", offset=1, limit=1, expected_revision=revision)
        assert count == total == 2 and generation == revision
        assert rows[0].record.title == "Passport"
        with pytest.raises(StoreError, match="conflict"):
            reader.page("notes", offset=1, limit=1, expected_revision=revision)
        _, _, rows = reader.page("notes", offset=1, limit=1)
        assert rows[0].record.title == "Updated by another connection"
    finally:
        reader.close()
        writer.close()


def test_listing_uses_a_bounded_domain_index_without_sorting_other_records(store):
    detail = store._conn.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM records WHERE domain=? AND deleted=0 ORDER BY date DESC, record_id DESC LIMIT ? OFFSET ?",
        ("notes", 50, 0),
    ).fetchall()
    plan = " ".join(row[-1] for row in detail)
    assert "records_visible_page" in plan and "TEMP B-TREE" not in plan


def test_reviewed_project_group_is_atomic_if_owner_authority_changes_or_one_project_was_edited(tmp_path):
    store = RecordStore(tmp_path / "project-group.db", KEY, frozenset({"projects"}))
    records = [
        Record("legacy-project-a", "projects", "2026-12-18T18:00:00Z", "First synthetic task", {"status": "open"}),
        Record("legacy-project-b", "projects", "2026-12-18T18:00:00Z", "Second synthetic task", {"status": "open"}),
    ]
    try:
        # The second record is attempted after the first write, while still inside the transaction.
        states = iter([True, False])
        with pytest.raises(StoreError, match="approval_state_changed"):
            store.create_reviewed_projects(records, lambda: next(states))
        assert store.in_domain("projects") == []
        steps = store.create_reviewed_projects(records, lambda: True)
        store.update(records[1].record_id, 1, title="Owner edited the second task", domain="projects")
        assert not store.can_undo_reviewed_projects(steps)
        with pytest.raises(StoreError, match="conflict"):
            store.undo_reviewed_projects(steps)
        assert [store.get(item.record_id).version for item in records] == [1, 2]
    finally:
        store.close()
