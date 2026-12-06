"""Stage 4, UC-L15 / S4-X02: an owner-chosen backup destination, a daily schedule run by the Core's tick, retention of verified backups, and the signed owner-only 1.1 routes. Synthetic data only."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, RLock

import pytest
from conftest import KEY
from kit.db import connect

from atlas_core import backup, backup_schedule
from atlas_core.backup import verify_backup
from atlas_core.backup_schedule import BackupSchedule, KeyedBackups
from atlas_core.contracts import validate

pytestmark = pytest.mark.criterion(15)
PASS = "correct horse battery staple"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 23, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def setup(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    conn = connect(data / "tasks.db", KEY + "t")
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('synthetic')")
    conn.commit()
    conn.close()
    dest = tmp_path / "dest"
    dest.mkdir()
    clock = Clock()
    engine = KeyedBackups(data, {"tasks.db": KEY + "t"}, {"model_record": "6b" * 32}, lambda: PASS, clock)
    return data, dest, clock, engine


def schedule(data, engine, clock):
    return BackupSchedule(data, engine, clock, tz=UTC)


def backups_in(dest: Path) -> list[str]:
    return sorted(p.name for p in dest.iterdir() if p.name.startswith("atlas-backup-"))


def checked(status):
    validate("BackupStatus", status, "1.1")
    return status


def test_a_destination_must_be_an_existing_writable_folder_outside_the_data_folder(setup, tmp_path, monkeypatch):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    assert checked(s.status())["destination_state"] == "not_set"
    (tmp_path / "a-file").write_text("x")
    (data / "inside").mkdir()
    for raw, code in (
        ("relative/folder", "destination_not_absolute"),
        (str(tmp_path / "nowhere"), "destination_missing"),
        (str(tmp_path / "a-file"), "destination_not_a_folder"),
        (str(data / "inside"), "destination_inside_data_folder"),
        (str(data), "destination_inside_data_folder"),
    ):
        refused = checked(s.configure({"destination": raw}))
        assert refused["refused"] == code and refused["destination"] is None, raw  # nothing changed
    real_open = os.open

    def read_only(path, flags, *args):
        if ".atlas-probe-" in str(path):
            raise PermissionError(13, "read-only")  # what the operating system reports for a read-only volume or share
        return real_open(path, flags, *args)

    monkeypatch.setattr(backup_schedule.os, "open", read_only)
    assert s.configure({"destination": str(dest)})["refused"] == "destination_not_writable"
    monkeypatch.undo()
    accepted = checked(s.configure({"destination": str(dest), "daily_hour": 3, "keep": 2}))
    assert "refused" not in accepted and accepted["destination_state"] == "ready" and accepted["daily_hour"] == 3 and accepted["keep"] == 2
    assert not list(dest.iterdir())  # the probe left nothing behind


def test_the_schedule_is_persisted_and_the_tick_backs_up_once_a_day_after_the_chosen_hour(setup):
    data, dest, clock, engine = setup
    schedule(data, engine, clock).configure({"destination": str(dest), "daily_hour": 3})
    s = schedule(data, engine, clock)  # a restarted Core reads the owner's settings back
    assert s.status()["daily_hour"] == 3 and s.status()["destination"] == str(dest)
    s.tick()
    assert backups_in(dest) == []  # 01:00: not yet
    clock.now = clock.now.replace(hour=3)
    s.tick()
    assert len(backups_in(dest)) == 1 and checked(s.status())["last_outcome"] == "backed_up" and s.status()["verified_backups"] == 1
    clock.now += timedelta(hours=2)
    s.tick()
    assert len(backups_in(dest)) == 1  # once a day
    clock.now += timedelta(days=1)
    schedule(data, engine, clock).tick()
    assert len(backups_in(dest)) == 2
    s.configure({"daily_hour": None})
    clock.now += timedelta(days=1)
    s.tick()
    assert len(backups_in(dest)) == 2  # the schedule is off


def test_a_missing_destination_is_skipped_and_reported_and_the_backup_runs_once_it_is_back(setup, tmp_path):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "daily_hour": 0})
    dest.rename(tmp_path / "unplugged")
    s.tick()
    status = checked(s.status())
    assert status["last_outcome"] == "destination_missing" and status["destination_state"] == "missing" and not dest.exists()  # never created
    (tmp_path / "unplugged").rename(dest)
    clock.now += timedelta(minutes=5)
    s.tick()
    assert checked(s.status())["last_outcome"] == "backed_up" and len(backups_in(dest)) == 1


@pytest.mark.parametrize("new_hour", [None, 3])
def test_a_tick_waiting_for_the_lock_uses_the_owners_updated_schedule(setup, new_hour):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "daily_hour": 0})
    mutex, waiting = RLock(), Event()

    class ObservedLock:
        def __enter__(self):
            waiting.set()
            return mutex.__enter__()

        def __exit__(self, *exc):
            return mutex.__exit__(*exc)

    s._lock = ObservedLock()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with mutex:
            tick = pool.submit(s.tick)
            assert waiting.wait(timeout=5)
            s.configure({"daily_hour": new_hour})
        tick.result(timeout=5)
    assert s.status()["last_outcome"] is None
    assert backups_in(dest) == []


def test_retention_keeps_the_newest_verified_backups_and_never_deletes_an_unverified_or_foreign_one(setup, tmp_path):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "keep": 2})
    made = []
    for _ in range(3):
        s.backup_now()
        made.append(backups_in(dest)[-1])
        clock.now += timedelta(minutes=1)
    assert backups_in(dest) == made[1:]  # the oldest verified one went
    damaged = dest / made[1] / "tasks.db"
    damaged.write_bytes(damaged.read_bytes()[:-50])  # an older backup that no longer verifies
    (dest / "atlas-backup-notes").mkdir()  # not a name this module makes
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (dest / "atlas-backup-20200101T000000Z").symlink_to(elsewhere)  # a link is never followed or removed
    for _ in range(2):
        status = s.backup_now()
        clock.now += timedelta(minutes=1)
    assert checked(status)["last_outcome"] == "backed_up" and status["verified_backups"] == 2
    left = backups_in(dest)
    assert made[1] in left and "atlas-backup-notes" in left and "atlas-backup-20200101T000000Z" in left and made[2] not in left
    newest = max(n for n in left if n not in ("atlas-backup-notes", "atlas-backup-20200101T000000Z"))
    assert status["latest_verified_at"] == datetime.strptime(newest, "atlas-backup-%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()
    s.configure({"keep": 1})
    s.backup_now()
    assert s.status()["verified_backups"] == 1 and (dest / backups_in(dest)[-1]).is_dir()  # the newest verified backup is never deleted


def test_verify_now_reports_the_newest_backup_and_a_tampered_one_by_its_code(setup):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    assert checked(s.verify_now())["last_outcome"] == "destination_not_set"
    s.configure({"destination": str(dest)})
    assert checked(s.verify_now())["last_outcome"] == "no_backup_yet"
    s.backup_now()
    assert checked(s.verify_now())["last_outcome"] == "verified"
    newest = dest / backups_in(dest)[-1] / "tasks.db"
    raw = bytearray(newest.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    newest.write_bytes(bytes(raw))
    assert checked(s.verify_now())["last_outcome"] == "hash_mismatch"
    clock.now += timedelta(minutes=1)
    assert s.backup_for_update() is True  # a fresh backup verifies again


def test_retention_does_not_delete_another_installations_backup_with_the_same_passphrase(setup, tmp_path):
    data, dest, clock, engine = setup
    other_data = tmp_path / "other-data"
    other_data.mkdir()
    other_key = KEY + "x"
    other = connect(other_data / "tasks.db", other_key)
    other.execute("CREATE TABLE t (x TEXT)")
    other.execute("INSERT INTO t VALUES ('other installation')")
    other.commit()
    other.close()
    foreign = KeyedBackups(other_data, {"tasks.db": other_key}, {}, lambda: PASS, clock).make(dest)
    assert verify_backup(foreign, PASS).ok
    assert not engine.verify(foreign).ok

    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "keep": 1})
    clock.now += timedelta(minutes=1)
    assert s.backup_now()["last_outcome"] == "backed_up"
    assert checked(s.status())["verified_backups"] == 1
    assert verify_backup(foreign, PASS).ok and len(backups_in(dest)) == 2


def test_verification_requires_the_recovered_store_key_to_match_the_live_key(setup, monkeypatch):
    _data, dest, _clock, engine = setup
    folder = engine.make(dest)
    authenticate = backup.recover_keys

    def wrong_recovered_key(path, phrase):
        return {**authenticate(path, phrase), "db:tasks.db": KEY + "x"}

    monkeypatch.setattr(backup, "recover_keys", wrong_recovered_key)
    result = engine.verify(folder)
    assert not result.authenticated and result.problems == ("db_unreadable",)


def test_a_failed_backup_is_reported_and_is_not_a_pre_update_backup(setup):
    data, dest, clock, _engine = setup
    bad = KeyedBackups(data, {"tasks.db": KEY + "t"}, {}, lambda: "short", clock)
    s = schedule(data, bad, clock)
    s.configure({"destination": str(dest)})
    assert s.backup_for_update() is False and checked(s.status())["last_outcome"] == "weak_passphrase" and backups_in(dest) == []


def test_a_hash_only_check_never_reports_a_recoverable_backup_or_prunes_an_older_one(setup, monkeypatch):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "keep": 1})
    assert s.backup_for_update()
    (existing,) = backups_in(dest)
    clock.now += timedelta(minutes=1)
    monkeypatch.setattr(engine, "verify", verify_backup)

    assert not s.backup_for_update()
    assert checked(s.status())["last_outcome"] == "verification_failed"
    assert checked(s.verify_now())["last_outcome"] == "verification_failed"
    assert len(backups_in(dest)) == 2 and (dest / existing).is_dir()
