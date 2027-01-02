"""Restore then migrate: a backup made from an old-schema tasks.db (version 1) is restored and opened by the current code, which upgrades it. Synthetic data only."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atlas_core.backup import create_backup, restore_backup
from atlas_core.tasks import SCHEMA_VERSION, TaskStore

pytestmark = pytest.mark.criterion(15)

FIXTURE = Path(__file__).parent / "fixtures" / "tasks_schema_v1.db"
FIXTURE_KEY = "5" * 64  # synthetic
PASS = "correct horse battery staple"
NOW = lambda: datetime(2026, 12, 2, 3, 0, tzinfo=UTC)  # noqa: E731


def test_an_old_schema_backup_restores_and_the_current_code_migrates_it(tmp_path):
    data = tmp_path / "core"
    data.mkdir()
    shutil.copyfile(FIXTURE, data / "tasks.db")
    folder = create_backup(data, tmp_path / "backups", db_keys={"tasks.db": FIXTURE_KEY}, keys={"db:tasks.db": FIXTURE_KEY}, passphrase=PASS, clock=NOW)
    provisioned: dict[str, str] = {}
    target = tmp_path / "restored"
    report = restore_backup(folder, PASS, target, provision_keys=provisioned.update)
    assert report.rows["tasks.db"]["tasks"] == 1 and provisioned["db:tasks.db"] == FIXTURE_KEY
    restored = target / "tasks.db"
    assert restored.read_bytes() != FIXTURE.read_bytes()  # the restored copy is a fresh encrypted copy, not the fixture itself

    store = TaskStore(restored, provisioned["db:tasks.db"])  # the current code opens the version-1 snapshot and upgrades it
    try:
        assert store.objective("task-v1-0001") == "Synthetic v1 objective"
        assert store.answer("task-v1-0001") == {"synthetic": True}
        assert store.is_paused("task-v1-0001") is False
    finally:
        store.close()

    again = TaskStore(restored, provisioned["db:tasks.db"])  # a second start on the restored, upgraded copy is a no-op
    again.close()
    from atlas_core.backup import verify_backup

    assert verify_backup(folder, PASS).authenticated  # the backup itself is untouched by the restore and the upgrade
    assert SCHEMA_VERSION >= 4
