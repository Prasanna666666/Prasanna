"""UC-L18: a migration writes only after a verified encrypted snapshot of the store exists beside it."""

from atlas_core.records import Record
from atlas_core.recordstore import RecordStore

KEY = "synthetic-snapshot-key"


def test_a_snapshot_before_migration_opens_with_the_key_and_holds_the_same_records(tmp_path):
    from kit.db import connect

    path = tmp_path / "records.db"
    store = RecordStore(path, KEY, frozenset({"notes"}))
    store.create(Record("p-1", "notes", "2026-10-18T00:00:00+00:00", "Synthetic note", {"text": "synthetic"}))
    snap = store.snapshot_before_migration()
    store.close()
    assert snap.parent == tmp_path and snap.name.startswith("records.pre-migration-") and snap.suffix == ".db"
    assert snap.stat().st_mode & 0o777 == 0o600
    copy = connect(snap, KEY)
    assert copy.execute("SELECT count(*) FROM records").fetchone()[0] == 1
    copy.close()


def test_a_snapshot_never_reuses_a_name_already_in_use(tmp_path, monkeypatch):
    # Audit finding 25 follow-up (21 Dec): the copy is created with O_EXCL, so a file already at the name is refused and kept.
    import datetime as real_datetime

    import pytest

    from atlas_core import recordstore

    path = tmp_path / "records.db"
    store = RecordStore(path, KEY, frozenset({"notes"}))
    fixed = real_datetime.datetime(2026, 12, 21, 9, 0, 0, 1, tzinfo=real_datetime.UTC)

    class FixedClock(real_datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(recordstore, "datetime", FixedClock)
    taken = tmp_path / "records.pre-migration-20261221T090000000001Z.db"
    taken.write_bytes(b"someone else's file")
    with pytest.raises(FileExistsError):
        store.snapshot_before_migration()
    store.close()
    assert taken.read_bytes() == b"someone else's file"
