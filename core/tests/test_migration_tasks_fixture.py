"""Schema upgrade of a real old-schema tasks.db (schema version 1, built with the version-1 DDL and committed as tests/fixtures/tasks_schema_v1.db). Synthetic data only."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from kit.db import connect

from atlas_core.tasks import SCHEMA_VERSION, TaskStore

pytestmark = pytest.mark.criterion(15)

FIXTURE = Path(__file__).parent / "fixtures" / "tasks_schema_v1.db"
FIXTURE_KEY = "5" * 64  # synthetic key the fixture was encrypted with; not a real key
V1_COLUMNS = {
    "task_id",
    "state",
    "created_at",
    "updated_at",
    "deadline",
    "attempt",
    "cancel_requested",
    "source_scope",
    "budget",
    "idempotency_key",
    "request_hash",
    "objective",
    "checkpoint_step",
    "checkpoint_data",
    "terminal_reason",
    "policy_decision",
    "started_at",
    "finished_at",
    "audit_ref",
}  # the version-1 tasks table, before creator, pinned, archived and paused were added


def columns(path: Path) -> set[str]:
    conn = connect(path, FIXTURE_KEY)
    try:
        return {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    finally:
        conn.close()


def version(path: Path) -> int:
    conn = connect(path, FIXTURE_KEY)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def test_the_committed_fixture_is_a_real_version_one_store():
    assert FIXTURE.is_file()
    assert version(FIXTURE) == 1 and columns(FIXTURE) == V1_COLUMNS


def test_opening_the_old_fixture_upgrades_it_in_place_and_keeps_its_rows(tmp_path):
    path = tmp_path / "tasks.db"
    shutil.copyfile(FIXTURE, path)
    store = TaskStore(path, FIXTURE_KEY)
    try:
        assert store.objective("task-v1-0001") == "Synthetic v1 objective" and store.record("task-v1-0001")["state"] == "completed"
        assert store.answer("task-v1-0001") == {"synthetic": True}
        assert store.creator("task-v1-0001") is None  # a task made before creator existed has no recorded creator
        assert store.is_paused("task-v1-0001") is False
        assert store.conversations() and all(c["task_id"] for c in store.conversations())
    finally:
        store.close()
    assert version(path) == SCHEMA_VERSION
    assert columns(path) == V1_COLUMNS | {"creator", "pinned", "archived", "paused"}


def test_reopening_the_upgraded_fixture_changes_nothing(tmp_path):
    path = tmp_path / "tasks.db"
    shutil.copyfile(FIXTURE, path)
    TaskStore(path, FIXTURE_KEY).close()
    before = columns(path)
    TaskStore(path, FIXTURE_KEY).close()  # the upgrade is idempotent: a second open adds nothing and keeps the version
    assert columns(path) == before and version(path) == SCHEMA_VERSION


def test_the_fixture_is_refused_under_the_wrong_key_without_changing_it(tmp_path):
    path = tmp_path / "tasks.db"
    shutil.copyfile(FIXTURE, path)
    with pytest.raises(Exception):  # noqa: B017 - any refusal from the encrypted open is enough; the file must stay version 1
        TaskStore(path, "6" * 64)
    assert version(path) == 1 and columns(path) == V1_COLUMNS
