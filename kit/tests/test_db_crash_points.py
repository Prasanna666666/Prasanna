"""A stop at any step of turning a plain database into an encrypted one never loses the data, never reports success before the checks, and after the next start leaves one good encrypted file and no plain copy."""

import sqlite3
from pathlib import Path

import pytest

from kit import db

KEY = "crash-test-key"


def _plain(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
    conn.executemany("INSERT INTO t (body) VALUES (?)", [(f"private row {i}",) for i in range(40)])
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()


def _boom(*_args, **_kwargs):
    raise OSError("the power went out")


def _fail_nth_rename(monkeypatch, nth: int) -> None:
    real = Path.rename
    seen = {"n": 0}

    def rename(self, target):
        seen["n"] += 1
        if seen["n"] == nth:
            raise OSError("the power went out")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)


def _fail_nth_verification(monkeypatch, nth: int) -> None:
    real = db._verified
    seen = {"n": 0}

    def verified(*args, **kwargs):
        seen["n"] += 1
        if seen["n"] == nth:
            raise OSError("the power went out")
        return real(*args, **kwargs)

    monkeypatch.setattr(db, "_verified", verified)


STOPS = {
    "while copying": lambda mp: mp.setattr(db, "_export", _boom),
    "while verifying the copy": lambda mp: _fail_nth_verification(mp, 1),
    "before the original is moved aside": lambda mp: _fail_nth_rename(mp, 1),
    "between the two renames": lambda mp: _fail_nth_rename(mp, 2),
    "while verifying the swapped file": lambda mp: _fail_nth_verification(mp, 2),
    "while overwriting the plain copy": lambda mp: mp.setattr(db, "_scrub", _boom),
}


@pytest.mark.parametrize("stop", list(STOPS))
def test_a_stop_is_never_reported_as_success_and_the_next_start_leaves_one_good_encrypted_file(tmp_path, monkeypatch, stop):
    path = tmp_path / "a.db"
    _plain(path)
    with monkeypatch.context() as stopped:
        STOPS[stop](stopped)
        with pytest.raises(OSError):
            db.encrypt_in_place(path, KEY)  # it raised: it did not say "encrypted"
    # the next start, with everything working again
    assert db.encrypt_in_place(path, KEY) in (True, False)
    conn = db.connect(path, KEY)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 40
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()
    for other in tmp_path.iterdir():
        if other.name != path.name and not other.name.endswith(".lock"):
            raise AssertionError(f"a file was left behind after a stop {stop}: {other.name}")
    assert b"private row" not in path.read_bytes(), "the file is encrypted"


@pytest.mark.parametrize("stop", ["while copying", "while verifying the copy", "before the original is moved aside"])
def test_before_the_swap_the_original_is_still_the_valid_database(tmp_path, monkeypatch, stop):
    path = tmp_path / "a.db"
    _plain(path)
    before = path.read_bytes()
    with monkeypatch.context() as stopped:
        STOPS[stop](stopped)
        with pytest.raises(OSError):
            db.encrypt_in_place(path, KEY)
    assert path.read_bytes() == before


def test_a_stop_between_the_two_renames_is_recovered_by_the_next_connect_not_replaced_by_an_empty_file(tmp_path, monkeypatch):
    """R1: the next start opens the database with connect(); it must bring back the complete copy, never create an empty encrypted file."""
    path = tmp_path / "a.db"
    _plain(path)
    with monkeypatch.context() as stopped:
        _fail_nth_rename(stopped, 2)
        with pytest.raises(OSError):
            db.encrypt_in_place(path, KEY)
    conn = db.connect(path, KEY)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 40
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    conn.close()
    assert b"private row" not in path.read_bytes()


def test_the_encrypted_copy_is_synced_to_disk_before_it_replaces_the_original(tmp_path, monkeypatch):
    """R1: fsync of the encrypted copy happens before the first rename."""
    path = tmp_path / "a.db"
    _plain(path)
    events: list[tuple[str, str]] = []
    real_fsync, real_rename = db._fsync_file, Path.rename

    def fsync(target):
        events.append(("fsync", Path(target).name))
        return real_fsync(target)

    def rename(self, target):
        events.append(("rename", self.name))
        return real_rename(self, target)

    monkeypatch.setattr(db, "_fsync_file", fsync)
    monkeypatch.setattr(Path, "rename", rename)
    assert db.encrypt_in_place(path, KEY) is True
    assert events.index(("fsync", "a.db.encrypting")) < events.index(("rename", "a.db.encrypting"))


def test_a_failed_key_statement_closes_the_connection(tmp_path, monkeypatch):
    """R1: a connection whose PRAGMA key fails is closed, not left open."""
    from sqlcipher3 import dbapi2 as cipher

    closed: list[bool] = []

    class FailingKey:
        def execute(self, sql, *args):
            raise cipher.DatabaseError("cannot set key")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(cipher, "connect", lambda *a, **k: FailingKey())
    with pytest.raises(cipher.DatabaseError):
        db.connect(tmp_path / "k.db", key="k")
    assert closed == [True]
