"""A task store whose constructor fails must not leave its database connection open (ATLAS-CORE-084 class)."""

from __future__ import annotations

import pytest

from atlas_core import tasks
from atlas_core.errors import CoreError
from atlas_core.tasks import SCHEMA_VERSION, TaskStore

KEY = "a" * 64


def test_a_store_refused_for_a_newer_schema_closes_its_connection(tmp_path, monkeypatch):
    path = tmp_path / "tasks.db"
    store = TaskStore(path, KEY)
    store._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    store.close()
    opened: list[object] = []
    real_connect = tasks.connect

    def spy(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(tasks, "connect", spy)
    with pytest.raises(CoreError):
        TaskStore(path, KEY)
    assert len(opened) == 1
    with pytest.raises(Exception, match="closed database"):  # a closed connection refuses every statement
        opened[0].execute("SELECT 1")
