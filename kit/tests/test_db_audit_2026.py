"""Regression tests from the 20 Dec 2026 audit: an encrypted database is backed up encrypted with the key it was opened with (however the key was given), and a folder name with an apostrophe converts."""

import sqlite3

import pytest

from kit import db


def test_a_pre_upgrade_backup_of_a_database_opened_with_a_code_key_is_encrypted(tmp_path, monkeypatch):
    monkeypatch.delenv("ATLAS_DB_KEY", raising=False)
    monkeypatch.delenv("ATLAS_DB_KEY_FILE", raising=False)
    conn = db.connect(tmp_path / "data.db", key="correct horse")
    conn.execute("CREATE TABLE secrets (v TEXT)")
    conn.execute("INSERT INTO secrets VALUES ('TOPSECRET')")
    conn.commit()
    backup = db.copy_before_upgrade(conn)
    conn.close()
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(str(backup)).execute("SELECT v FROM secrets").fetchall()
    assert [r[0] for r in db.connect(backup, key="correct horse").execute("SELECT v FROM secrets")] == ["TOPSECRET"]


def test_a_folder_with_an_apostrophe_converts_and_opens_with_the_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ATLAS_DB_KEY", raising=False)
    folder = tmp_path / "O'Brien"
    folder.mkdir()
    plain = folder / "plain.db"
    raw = sqlite3.connect(str(plain))
    raw.execute("CREATE TABLE t (v TEXT)")
    raw.execute("INSERT INTO t VALUES ('x')")
    raw.commit()
    raw.close()
    assert db.encrypt_in_place(plain, "k") is True
    assert [r[0] for r in db.connect(plain, key="k").execute("SELECT v FROM t")] == ["x"]
