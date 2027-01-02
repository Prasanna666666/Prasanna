"""UC-L18 (reviewer P1): the pre-migration Finance snapshot must include committed rows still held in the WAL file."""

import sqlite3

from atlas_core import maintenance


def test_snapshot_before_migration_includes_committed_rows_still_in_the_wal(tmp_path):
    destination = tmp_path / "finance-records.db"
    writer = sqlite3.connect(str(destination))
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")  # keep the committed row in the -wal file, never checkpointed
    writer.execute("CREATE TABLE transactions (id INTEGER PRIMARY KEY, note TEXT)")
    writer.execute("INSERT INTO transactions VALUES (1, 'synthetic committed row')")
    writer.commit()
    wal = destination.with_name(destination.name + "-wal")
    assert wal.exists() and wal.stat().st_size > 0  # the committed row is only in the WAL at this point
    try:
        maintenance._snapshot_before_migration(destination)
        snapshots = sorted(tmp_path.glob("finance-records.pre-migration-*.db"))
        assert len(snapshots) == 1
        reader = sqlite3.connect(str(snapshots[0]))
        try:
            rows = reader.execute("SELECT note FROM transactions").fetchall()
        finally:
            reader.close()
    finally:
        writer.close()
    assert rows == [("synthetic committed row",)]
