"""Stage 4, UC-L15 / S4-X02: an owner-chosen backup destination, a daily schedule run by the Core's tick, retention of verified backups, and the signed owner-only 1.1 routes. Synthetic data only."""

from __future__ import annotations

import json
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
    authenticate = backup._recover_manifest_keys

    def wrong_recovered_key(path, manifest, phrase):
        return {**authenticate(path, manifest, phrase), "db:tasks.db": KEY + "x"}

    monkeypatch.setattr(backup, "_recover_manifest_keys", wrong_recovered_key)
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


def test_low_space_defers_manual_and_scheduled_backups_and_recovers_same_day(setup):
    data, dest, clock, engine = setup
    ready = False

    def storage_allows(path):
        assert path == dest.resolve()
        return ready

    s = BackupSchedule(data, engine, clock, tz=UTC, storage_allows=storage_allows)
    s.configure({"destination": str(dest), "daily_hour": 0})
    assert checked(s.backup_now())["last_outcome"] == "not_enough_space"
    s.tick()
    assert checked(s.status())["last_outcome"] == "not_enough_space"
    assert backups_in(dest) == []
    ready = True
    s.tick()
    assert checked(s.status())["last_outcome"] == "backed_up"
    assert len(backups_in(dest)) == 1
    s.tick()
    assert len(backups_in(dest)) == 1


def test_changing_destination_does_not_carry_old_verification_or_daily_attempt(setup, tmp_path):
    data, original, clock, engine = setup
    second = tmp_path / "replacement"
    second.mkdir()
    s = schedule(data, engine, clock)
    s.configure({"destination": str(original), "daily_hour": 0})
    s.tick()
    old = checked(s.status())
    assert old["verified_backups"] == 1 and old["last_outcome"] == "backed_up"
    unchanged = checked(s.configure({"destination": str(original), "keep": 3}))
    assert unchanged["latest_verified_at"] == old["latest_verified_at"]
    moved = checked(s.configure({"destination": str(second)}))
    assert moved["verified_backups"] == 0 and moved["latest_verified_at"] is None and moved["last_outcome"] is None
    reopened = schedule(data, engine, clock)
    assert checked(reopened.status()) == moved
    reopened.tick()
    assert len(backups_in(second)) == len(backups_in(original)) == 1
    assert checked(reopened.status())["last_outcome"] == "backed_up"


def test_saved_memory_is_an_explicit_encrypted_backup_option_and_restore_does_not_restore_source_access(setup, tmp_path):
    from test_maintenance import _Items

    from atlas_core.backup import recover_keys, restore_backup
    from atlas_core.maintenance import provision_staged
    from atlas_core.memory import MemoryStore

    data, dest, clock, engine = setup
    key = KEY + "m"
    engine.db_keys = {**engine.db_keys, "memory.db": key}
    memory = MemoryStore(data / "memory.db", key, clock, source_binding=lambda _: ("old-grant", "a" * 64))
    try:
        fact = memory.remember("A checked owner statement.", topic="test topic")
        refreshed = memory.correct(fact["memory_id"], fact["version"], "A corrected checked statement.")
        memory.remember("Private source-linked phrase.", source={"source_id": "d" + "0" * 24})
        manager = schedule(data, engine, clock)
        assert not checked(manager.status())["include_memory"] and manager.status()["can_include_memory"]
        assert checked(manager.configure({"include_memory": True}))["refused"] == "destination_not_set"
        manager.configure({"destination": str(dest)})
        reviewed = {"include_memory": True, "reviewed_destination": manager.status()["memory_destination_stamp"]}
        assert manager.backup_now()["last_outcome"] == "backed_up"
        [initial] = backups_in(dest)
        assert not (dest / initial / "memory.db").exists()
        assert "db:memory.db" not in recover_keys(dest / initial, PASS)
        denied = checked(manager.configure(reviewed, owner_active=lambda: False))
        assert not denied["include_memory"] and denied["refused"] == "backup_authority_ended"
        assert checked(manager.configure(reviewed))["include_memory"]
        clock.now += timedelta(minutes=1)
        assert manager.backup_now()["last_outcome"] == "backed_up"
        latest = dest / backups_in(dest)[-1]
        assert "A corrected checked statement." not in repr((latest / "memory.db").read_bytes())
        assert not (latest / "memory.db").read_bytes().startswith(b"SQLite format 3\x00")
        assert recover_keys(latest, PASS)["db:memory.db"] == key
        assert verify_backup(latest, PASS).memory_included is True
        assert verify_backup(dest / initial, PASS).memory_included is False
        assert verify_backup(latest).memory_included is None
        assert verify_backup(latest, "incorrect passphrase").memory_included is None
        from io import StringIO

        from atlas_core.maintenance import run

        key_access = {
            "read_key": lambda _: pytest.fail("verification must not read the live Keychain"),
            "write_keys": lambda _: pytest.fail("verification must not modify the live Keychain"),
        }
        verified = StringIO()
        assert run(["verify", str(latest)], stdin=StringIO(PASS + "\n"), out=verified, **key_access) == 0
        assert verified.getvalue() == "verify: ok authenticated with saved memory\n"
        unchecked = StringIO()
        assert run(["verify", str(latest)], stdin=StringIO("\n"), out=unchecked, **key_access) == 0
        assert unchecked.getvalue() == "verify: ok\n"
        restored, items = tmp_path / "restored", _Items()
        lock = tmp_path / "restore-key.lock"
        restore_backup(latest, PASS, restored, provision_keys=lambda bundle: provision_staged(items, bundle, restored, lock), reenrol_owner=True)
        assert items.live()["atlas-memory-store"] == key
        recovered = MemoryStore(restored / "memory.db", items.live()["atlas-memory-store"], clock, source_binding=lambda _: None)
        try:
            visible = recovered.search()
            assert "A corrected checked statement." in repr(visible) and "Private source-linked phrase." not in repr(visible)
            assert refreshed["version"] == 2 and "A checked owner statement." in repr(visible)
        finally:
            recovered.close()
        another = tmp_path / "another"
        another.mkdir()
        assert not checked(manager.configure({"destination": str(another)}))["include_memory"]
        assert not checked(schedule(data, engine, clock).status())["include_memory"]
        assert (latest / "memory.db").is_file()  # disabling the next copy does not erase older backups
    finally:
        memory.close()


def test_memory_backup_option_fails_closed_when_store_is_not_available(setup):
    data, dest, clock, engine = setup
    manager = schedule(data, engine, clock)
    manager.configure({"destination": str(dest)})
    refused = checked(manager.configure({"include_memory": True}))
    assert not refused["include_memory"] and refused["refused"] == "memory_not_available"
    engine.db_keys = {**engine.db_keys, "memory.db": KEY + "m"}
    reviewed = {"include_memory": True, "reviewed_destination": manager.status()["memory_destination_stamp"]}
    assert checked(manager.configure(reviewed))["include_memory"]
    assert checked(manager.backup_now())["last_outcome"] == "memory_not_available"
    assert backups_in(dest) == []


def test_signed_backup_configuration_accepts_memory_only_from_the_active_local_owner(tmp_path):
    from test_operations_api import OpsWorld, _engine
    from test_trip_preparation import call

    source = tmp_path / "source"
    source.mkdir()
    dest = tmp_path / "copy"
    dest.mkdir()
    world = OpsWorld(source)
    coverage = _engine(source / "core", world.clock)
    key = KEY + "m"
    coverage.db_keys = {**coverage.db_keys, "memory.db": key}
    world.extra.update(backups=coverage, memory_key=key)
    core = world.build()
    try:
        endpoint = "/v1/backup/settings"
        result = call(world, core, "POST", endpoint, {"destination": str(dest)})
        assert result[0] == 200
        reviewed = {"include_memory": True, "reviewed_destination": result[1]["memory_destination_stamp"]}
        assert call(world, core, "POST", endpoint, reviewed, device=True)[0] == 403
        assert call(world, core, "POST", endpoint, {"include_memory": True})[0] == 400
        assert call(world, core, "POST", endpoint, {"include_memory": "yes"})[0] == 400
        assert not call(world, core, "GET", "/v1/backup")[1]["include_memory"]
        assert call(world, core, "POST", endpoint, reviewed)[1]["include_memory"]
        result = call(world, core, "POST", "/v1/backup/run")
        assert result[0] == 200 and result[1]["last_outcome"] == "backed_up"
        [folder] = backups_in(dest)
        assert (dest / folder / "memory.db").is_file()
    finally:
        world.close()


def test_saved_memory_backup_is_bound_to_the_actual_reviewed_destination_directory(setup, tmp_path):
    from atlas_core.memory import MemoryStore

    data, dest, clock, engine = setup
    key = KEY + "m"
    engine.db_keys = {**engine.db_keys, "memory.db": key}
    memory = MemoryStore(data / "memory.db", key, clock)
    memory.close()
    manager = schedule(data, engine, clock)
    manager.configure({"destination": str(dest)})
    stamp = manager.status()["memory_destination_stamp"]
    flags = {"include_memory": True, "reviewed_destination": stamp}
    displaced = tmp_path / "displaced"
    dest.rename(displaced)
    dest.mkdir()
    assert manager.status()["memory_destination_stamp"] != stamp
    assert checked(manager.configure(flags))["refused"] == "backup_destination_changed"
    reviewed_now = flags | {"reviewed_destination": manager.status()["memory_destination_stamp"]}
    assert checked(manager.configure(reviewed_now))["include_memory"]
    second_displacement = tmp_path / "displaced-again"
    dest.rename(second_displacement)
    dest.mkdir()
    assert checked(manager.backup_now())["last_outcome"] == "backup_destination_changed"
    assert backups_in(dest) == [] and backups_in(second_displacement) == []


def test_recovery_key_envelope_must_be_the_bounded_regular_archive_entry(setup, tmp_path):
    import json

    from atlas_core.backup import KEYS_FILE, MANIFEST, MAX_KEY_ENVELOPE_BYTES, BackupError, recover_keys

    data, dest, clock, engine = setup
    manager = schedule(data, engine, clock)
    assert manager.configure({"destination": str(dest)})["destination_state"] == "ready"
    assert manager.backup_now()["last_outcome"] == "backed_up"
    [name] = backups_in(dest)
    source = dest / name
    key_file = source / KEYS_FILE
    expected = recover_keys(source, PASS)

    copied = tmp_path / "outside-envelope"
    key_file.rename(copied)
    key_file.symlink_to(copied)
    with pytest.raises(BackupError, match="bad_passphrase"):
        recover_keys(source, PASS)
    key_file.unlink()
    copied.rename(key_file)
    assert recover_keys(source, PASS) == expected

    manifest_path = source / MANIFEST
    manifest = json.loads(manifest_path.read_text())
    manifest["files"][KEYS_FILE]["size"] = MAX_KEY_ENVELOPE_BYTES + 1
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(BackupError, match="bad_manifest"):
        recover_keys(source, PASS)
    assert not verify_backup(source, PASS).ok


def test_replacement_backup_keeps_old_access_history_through_two_replacements(setup, tmp_path, monkeypatch):
    from test_maintenance import _Items

    from atlas_core.access_history_backup import ARCHIVE, ARCHIVE_KEY, HISTORY_KEY, open_archive
    from atlas_core.backup import HISTORY_DIR, HISTORY_NAME, recover_keys, restore_backup
    from atlas_core.maintenance import provision_staged

    data, dest, clock, engine = setup
    original_key = KEY + "-old-designation"

    def write_designation(folder, key, label):
        conn = connect(folder / "designation.db", key)
        try:
            conn.execute("CREATE TABLE historic_source (label TEXT)")
            conn.execute("INSERT INTO historic_source VALUES (?)", (label,))
            conn.commit()
        finally:
            conn.close()

    write_designation(data, original_key, "Old Mac access history")
    first = backup.create_backup(data, dest, db_keys={**engine.db_keys, "designation.db": original_key}, keys=engine.keys, passphrase=PASS, clock=clock)
    replacement = tmp_path / "replacement"
    restored_keys: dict[str, str] = {}
    restore_backup(first, PASS, replacement, provision_keys=restored_keys.update, reenrol_owner=True)
    old_bytes = (replacement / HISTORY_DIR / HISTORY_NAME).read_bytes()
    assert restored_keys[HISTORY_KEY] == original_key
    current_key = restored_keys["db:designation.db"]
    assert current_key != original_key and not (replacement / "designation.db").exists()
    write_designation(replacement, current_key, "New Mac access history")
    clock.now += timedelta(minutes=1)

    next_engine = KeyedBackups(
        replacement,
        {"designation.db": current_key, **engine.db_keys},
        engine.keys,
        lambda: PASS,
        clock,
        history_keys=lambda: {HISTORY_KEY: restored_keys[HISTORY_KEY]},
    )
    second = next_engine.make(dest)
    verified = next_engine.verify(second)
    assert verified.ok and verified.authenticated and verified.archived_access_count == 1
    assert verify_backup(second).archived_access_count is None
    assert verify_backup(second, "incorrect passphrase").archived_access_count is None
    assert b"Old Mac access history" not in (second / ARCHIVE).read_bytes()
    bundle = recover_keys(second, PASS)
    [prior] = open_archive((second / ARCHIVE).read_bytes(), bundle[ARCHIVE_KEY])
    assert prior.content == old_bytes and prior.key == original_key
    another = tmp_path / "next replacement"
    newer: dict[str, str] = {}
    keychain = _Items()

    def install_replacement(bundle):
        provision_staged(keychain, bundle, another, tmp_path / "replacement-keychain.lock")
        newer.update(bundle)

    restore_backup(second, PASS, another, provision_keys=install_replacement, reenrol_owner=True)
    assert keychain.live()["atlas-designation-history-chain-store"] == newer[ARCHIVE_KEY]
    assert keychain.live()["atlas-designation-history-store"] == current_key
    assert keychain.live()["atlas-designation-store"] == newer["db:designation.db"]
    assert not (another / "designation.db").exists()
    assert newer["db:designation.db"] not in (original_key, current_key)
    assert newer[HISTORY_KEY] == current_key
    restored = open_archive((another / HISTORY_DIR / ARCHIVE).read_bytes(), newer[ARCHIVE_KEY])
    assert restored == (prior,)
    assert (another / HISTORY_DIR / HISTORY_NAME).read_bytes() == (second / "designation.db").read_bytes()
    assert (replacement / HISTORY_DIR / HISTORY_NAME).read_bytes() == old_bytes

    write_designation(another, newer["db:designation.db"], "Latest Mac access history")
    clock.now += timedelta(minutes=1)
    final = backup.create_backup(
        another,
        dest,
        db_keys={"designation.db": newer["db:designation.db"], **engine.db_keys},
        keys=engine.keys | {HISTORY_KEY: newer[HISTORY_KEY], ARCHIVE_KEY: newer[ARCHIVE_KEY]},
        passphrase=PASS,
        clock=clock,
    )
    final_bundle = recover_keys(final, PASS)
    saved = open_archive((final / ARCHIVE).read_bytes(), final_bundle[ARCHIVE_KEY])
    assert len(saved) == 2 and saved[0] == prior
    assert saved[1].key == current_key and saved[1].content == (second / "designation.db").read_bytes()
    from atlas_core.maintenance import _verify

    assert _verify([final], PASS) == (0, "verify: ok authenticated previous_access=2\n")
    assert _verify([final], "") == (0, "verify: ok\n")

    # A configured history bound must refuse the new backup rather than dropping the oldest journal.
    from atlas_core import access_history_backup

    monkeypatch.setattr(access_history_backup, "MAX_ITEMS", 1)
    clock.now += timedelta(minutes=1)
    before = backups_in(dest)
    with pytest.raises(backup.BackupError, match="access_history_unavailable"):
        backup.create_backup(
            another,
            dest,
            db_keys={"designation.db": newer["db:designation.db"], **engine.db_keys},
            keys=engine.keys | {HISTORY_KEY: newer[HISTORY_KEY], ARCHIVE_KEY: newer[ARCHIVE_KEY]},
            passphrase=PASS,
            clock=clock,
        )
    assert backups_in(dest) == before
    assert (another / HISTORY_DIR / ARCHIVE).read_bytes() == (second / ARCHIVE).read_bytes()


def test_backup_refuses_to_discard_old_access_history_when_its_key_is_missing(setup, tmp_path):
    from atlas_core.backup import HISTORY_DIR, HISTORY_NAME, BackupError
    from atlas_core.keyrestore import REPLACEMENT_ANCHOR_FILE

    data, dest, clock, engine = setup
    folder = data / HISTORY_DIR
    folder.mkdir(mode=0o700)
    history = folder / HISTORY_NAME
    history.write_bytes(b"synthetic unreadable previous access journal")
    history.chmod(0o400)
    (data / REPLACEMENT_ANCHOR_FILE).write_text("replacement marker")
    with pytest.raises(BackupError, match="access_history_unavailable"):
        engine.make(dest)
    manager = schedule(data, engine, clock)
    manager.configure({"destination": str(dest)})
    assert checked(manager.backup_now())["last_outcome"] == "access_history_unavailable"
    assert not list(dest.iterdir())
    assert history.read_bytes() == b"synthetic unreadable previous access journal"


def test_manual_backup_withdrawn_before_publication_leaves_existing_verified_folder_untouched(setup, monkeypatch):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "keep": 1})
    assert s.backup_now()["last_outcome"] == "backed_up"
    previous = backups_in(dest)
    clock.now += timedelta(days=1)
    active = True
    sync = backup._sync_completed_backup

    def end_at_publish(path, names):
        nonlocal active
        sync(path, names)
        active = False

    monkeypatch.setattr(backup, "_sync_completed_backup", end_at_publish)
    assert checked(s.backup_now(owner_active=lambda: active))["refused"] == "backup_authority_ended"
    assert backups_in(dest) == previous
    assert not list(dest.glob(".incomplete-*"))
    assert engine.verify(dest / previous[0]).ok


def test_manual_backup_withdrawn_after_publish_never_prunes_the_older_verified_copy(setup, monkeypatch):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "keep": 1})
    assert s.backup_now()["last_outcome"] == "backed_up"
    previous = backups_in(dest)
    clock.now += timedelta(days=1)
    active = True
    verify = engine.verify

    def end_at_verify(folder):
        nonlocal active
        result = verify(folder)
        active = False
        return result

    monkeypatch.setattr(engine, "verify", end_at_verify)
    outcome = checked(s.backup_now(owner_active=lambda: active))
    assert outcome["refused"] == "backup_authority_ended"
    folders = backups_in(dest)
    assert len(folders) == 2 and folders[0] == previous[0]
    assert all(verify(dest / folder).ok for folder in folders)


def test_a_backup_is_integrity_only_until_a_restore_drill_proves_that_same_backup(setup, tmp_path):
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest)})
    assert checked(s.status())["recovery"] == "none"
    status = checked(s.backup_now())
    assert status["recovery"] == "integrity_only" and status["restore_verified_at"] is None
    assert backup.run_restore_drill(dest / backups_in(dest)[-1], PASS, tmp_path / "scratch", data, clock).ok
    status = checked(s.status())
    assert status["recovery"] == "restore_verified" and status["restore_verified_at"] == clock.now.isoformat()
    clock.now += timedelta(minutes=1)
    status = checked(s.backup_now())  # a newer backup the drill did not restore
    assert status["recovery"] == "integrity_only" and status["restore_verified_at"] is None
    assert backup.run_restore_drill(dest / backups_in(dest)[-1], PASS, tmp_path / "scratch2", data, clock).ok
    clock.now += timedelta(days=91)  # an old drill no longer counts
    assert checked(s.status())["recovery"] == "integrity_only"


def settings_file(data) -> dict:
    return json.loads((data / backup_schedule.SETTINGS_FILE).read_text(encoding="utf-8"))


def test_the_daily_tick_runs_the_restore_drill_once_the_last_drill_is_thirty_days_old(setup):
    """A scheduled backup that verifies also gets a restore drill (same run_restore_drill as the owner's drill command) once the last drill is 30 days old, so the 90-day gate stays open."""
    data, dest, clock, engine = setup
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "daily_hour": 0})
    first = clock.now
    s.tick()
    assert checked(s.status())["last_outcome"] == "backed_up"
    assert backup.drill_proof(data, clock)[1] == first  # no drill had ever passed, so the first verified backup is drilled
    assert checked(s.status())["recovery"] == "restore_verified"
    clock.now = first + timedelta(days=29)
    s.tick()
    assert len(backups_in(dest)) == 2 and backup.drill_proof(data, clock)[1] == first  # not yet due
    clock.now = first + timedelta(days=30)
    s.tick()
    assert len(backups_in(dest)) == 3 and backup.drill_proof(data, clock)[1] == clock.now


class NoPhraseForDrill(KeyedBackups):
    def drill(self, folder, scratch):
        raise backup.BackupError("recovery_phrase_not_set")


def test_a_scheduled_drill_without_the_passphrase_is_recorded_as_not_run_and_the_backup_stands(setup):
    data, dest, clock, _ = setup
    engine = NoPhraseForDrill(data, {"tasks.db": KEY + "t"}, {"model_record": "6b" * 32}, lambda: PASS, clock)
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "daily_hour": 0})
    s.tick()
    assert checked(s.status())["last_outcome"] == "backed_up" and len(backups_in(dest)) == 1
    assert settings_file(data)["last_drill_outcome"] == "not_run_passphrase_not_available"
    assert backup.drill_proof(data, clock) is None and checked(s.status())["recovery"] == "integrity_only"


def test_a_backup_that_does_not_verify_is_never_drilled_by_the_tick(setup, monkeypatch):
    data, dest, clock, _ = setup
    drilled: list[Path] = []

    class DrillSpy(KeyedBackups):
        def drill(self, folder, scratch):
            drilled.append(folder)
            return super().drill(folder, scratch)

    engine = DrillSpy(data, {"tasks.db": KEY + "t"}, {"model_record": "6b" * 32}, lambda: PASS, clock)

    def unverified(folder):
        raise backup.BackupError("hash_mismatch")

    monkeypatch.setattr(engine, "verify", unverified)
    s = schedule(data, engine, clock)
    s.configure({"destination": str(dest), "daily_hour": 0})
    s.tick()
    assert checked(s.status())["last_outcome"] == "hash_mismatch" and drilled == []
    assert backup.drill_proof(data, clock) is None and settings_file(data).get("last_drill_outcome") is None
