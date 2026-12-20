"""A record store whose constructor fails must not leave its database connection open (ATLAS-CORE-084)."""

from __future__ import annotations

import sqlite3

import pytest

from atlas_core import recordstore


def test_a_store_that_fails_to_open_closes_its_connection(tmp_path, monkeypatch):
    path = tmp_path / "store.db"
    seed = sqlite3.connect(path)
    seed.execute("CREATE TABLE records (x TEXT)")  # the index DDL needs a `domain` column, so the constructor fails after connecting
    seed.commit()
    seed.close()
    opened: list[object] = []
    real_connect = recordstore.connect

    def spy(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(recordstore, "connect", spy)
    with pytest.raises(sqlite3.OperationalError):
        recordstore.RecordStore(path, None, frozenset({"calendar"}))
    assert len(opened) == 1
    with pytest.raises(sqlite3.ProgrammingError):  # a closed connection refuses every statement
        opened[0].execute("SELECT 1")
