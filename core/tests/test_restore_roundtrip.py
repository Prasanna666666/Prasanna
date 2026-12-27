"""Backup then restore round trip for the owner's Finance, Health and memory stores (UC-L15, UC-040). Synthetic data only. The restored database rows must equal the source rows, under the same key."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import KEY
from kit.db import EncryptionError, connect

from atlas_core.backup import create_backup, restore_backup
from atlas_core.memory import MemoryStore
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore
from atlas_core.tasks import TaskStore

pytestmark = pytest.mark.criterion(15)

PASS = "correct horse battery staple"
NOW = lambda: datetime(2026, 12, 1, 3, 0, tzinfo=UTC)  # noqa: E731
DB_KEYS = {
    "tasks.db": KEY + "t",
    "edits.db": KEY + "e",
    "designation.db": KEY + "d",
    "finance-records.db": KEY + "f",
    "health-records.db": KEY + "h",
    "memory.db": KEY + "m",
}
BUNDLE = {"documents": KEY + "o", "mail": KEY + "m", "model_record": "6b" * 32}
ROUND_TRIPPED = ("finance-records.db", "health-records.db", "memory.db")


def dump(path: Path, key: str) -> dict[str, list[tuple]]:
    """Every table of one encrypted database, rows in insertion order: the comparison a restore must pass."""
    conn = connect(path, key)
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: [tuple(r) for r in conn.execute(f'SELECT * FROM "{n}" ORDER BY rowid')] for n in names}  # nosec B608 - table names come from sqlite_master
    finally:
        conn.close()


def seed(data: Path) -> None:
    """Synthetic owner data in each store, written through the store's own code where one exists."""
    TaskStore(data / "tasks.db", DB_KEYS["tasks.db"]).close()
    conn = connect(data / "edits.db", DB_KEYS["edits.db"])
    conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    conn.execute("INSERT INTO notes (body) VALUES ('synthetic note')")
    conn.commit()
    conn.close()
    for domain in ("finance", "health"):
        store = RecordStore(data / f"{domain}-records.db", DB_KEYS[f"{domain}-records.db"], frozenset({domain}))
        fields = {"amount": "12.34", "currency": "EUR", "kind": "expense"} if domain == "finance" else {"measure": "weight", "value": "70", "unit": "kg"}
        store.create(Record(f"{domain}-1", domain, "2026-11-02", "synthetic", fields))
        store.create(Record(f"{domain}-2", domain, "2026-11-03", "synthetic", fields))
        store.close()
    memory = MemoryStore(data / "memory.db", DB_KEYS["memory.db"], NOW)
    memory.close()
    conn = connect(data / "memory.db", DB_KEYS["memory.db"])
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    assert tables, "the memory store creates its schema"
    conn.close()


def test_a_backup_restores_finance_health_and_memory_rows_equal_to_the_source(tmp_path):
    data = tmp_path / "core"
    data.mkdir()
    seed(data)
    folder = create_backup(data, tmp_path / "backups", db_keys=DB_KEYS, keys=BUNDLE, passphrase=PASS, clock=NOW, include_memory=True)
    provisioned: dict[str, str] = {}
    target = tmp_path / "restored"
    report = restore_backup(folder, PASS, target, provision_keys=provisioned.update)
    for name in ("tasks.db", "edits.db", *ROUND_TRIPPED):
        assert dump(target / name, DB_KEYS[name]) == dump(data / name, DB_KEYS[name]), name
        assert report.rows[name] == {t: len(rows) for t, rows in dump(data / name, DB_KEYS[name]).items()}, name
        assert provisioned[f"db:{name}"] == DB_KEYS[name]  # the restored key is the source key, so the copy opens exactly as the original did


def test_restored_finance_and_health_records_are_read_back_by_their_own_stores(tmp_path):
    data = tmp_path / "core"
    data.mkdir()
    seed(data)
    folder = create_backup(data, tmp_path / "backups", db_keys=DB_KEYS, keys=BUNDLE, passphrase=PASS, clock=NOW, include_memory=True)
    target = tmp_path / "restored"
    restore_backup(folder, PASS, target, provision_keys=lambda _keys: None)
    for domain in ("finance", "health"):
        restored = RecordStore(target / f"{domain}-records.db", DB_KEYS[f"{domain}-records.db"], frozenset({domain}))
        try:
            assert sorted(s.record.record_id for s in restored.in_domain(domain)) == [f"{domain}-1", f"{domain}-2"]
        finally:
            restored.close()
    reopened = MemoryStore(target / "memory.db", DB_KEYS["memory.db"], NOW)  # the restored memory store opens under its own key
    reopened.close()


def test_a_wrong_key_does_not_open_a_restored_finance_copy(tmp_path):
    data = tmp_path / "core"
    data.mkdir()
    seed(data)
    folder = create_backup(data, tmp_path / "backups", db_keys=DB_KEYS, keys=BUNDLE, passphrase=PASS, clock=NOW, include_memory=True)
    target = tmp_path / "restored"
    restore_backup(folder, PASS, target, provision_keys=lambda _keys: None)
    with pytest.raises(EncryptionError):
        dump(target / "finance-records.db", KEY + "x")
