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
