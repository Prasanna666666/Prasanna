"""Stage 4: backup, restore and key recovery (UC-L15, UC-040). Synthetic data only; the Keychain is a fake. A backup is trusted only after it verifies, a restore never resurrects a grant, and every refusal is a code."""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import KEY, SENTINEL_DOC
from test_app import World

from atlas_core.access import FakeOSPermissions
from atlas_core.app import Core, CoreConfig
from atlas_core.backup import BackupError, create_backup, recover_keys, restore_backup, verify_backup
from atlas_core.backup_schedule import BackupSchedule, KeyedBackups
from atlas_core.designation import InMemoryAnchor
from atlas_core.models import ModelStore

PASS = "correct horse battery staple"
DB_KEYS = {"tasks.db": KEY + "t", "designation.db": KEY + "d"}
BUNDLE = {"documents": KEY + "o", "mail": KEY + "m", "model_record": "6b" * 32}
NOW = lambda: datetime(2026, 11, 23, 3, 0, tzinfo=UTC)  # noqa: E731

pytestmark = pytest.mark.criterion(15)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.close()


def a_core_with_a_finished_task(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    client = world.client()
    task_id = client.ask(*world.question("en-total"))
    client.result(task_id)
    answer = json.dumps(core.service.answer(task_id), sort_keys=True)
    core.close()
    return task_id, answer


def make_backup(world, tmp_path):
    return create_backup(world.tmp / "core", tmp_path / "backups", db_keys=DB_KEYS, keys=BUNDLE, passphrase=PASS, clock=NOW)


def test_a_backup_verifies_holds_only_what_cannot_be_rebuilt_and_leaks_no_plaintext(world, tmp_path):
    _task_id, _answer = a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    assert sorted(p.name for p in folder.iterdir()) == ["clients.json", "designation.db", "keys.enc", "manifest.json", "tasks.db"] or sorted(
        p.name for p in folder.iterdir()
    ) == ["designation.db", "keys.enc", "manifest.json", "tasks.db"]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert {"documents.db", "mail.db", "models"} <= set(manifest["derived_not_backed_up"]) and manifest["grants_restored"] is False
    assert verify_backup(folder).ok and verify_backup(folder, PASS).authenticated
    assert all(os.stat(p).st_mode & 0o077 == 0 for p in folder.iterdir())  # owner-only
    blob = b"".join(p.read_bytes() for p in folder.iterdir())
    assert (
        b"1250.50" not in blob and SENTINEL_DOC.encode() not in blob and PASS.encode() not in blob and KEY.encode() not in blob
    )  # databases are encrypted, keys are wrapped


def test_a_corrupted_truncated_missing_or_tampered_backup_is_refused_with_a_code(world, tmp_path):
    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    cases = {}
    for name in ("flip", "truncate", "missing", "manifest", "keys"):
        copy = tmp_path / f"copy-{name}"
        shutil.copytree(folder, copy)
        cases[name] = copy
    data = bytearray((cases["flip"] / "tasks.db").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (cases["flip"] / "tasks.db").write_bytes(bytes(data))
    (cases["truncate"] / "tasks.db").write_bytes((cases["truncate"] / "tasks.db").read_bytes()[:-100])
    (cases["missing"] / "tasks.db").unlink()
    manifest = json.loads((cases["manifest"] / "manifest.json").read_text())
    manifest["created_at"] = "2020-01-01T00:00:00+00:00"  # an edit that keeps every hash valid but breaks the MAC
    (cases["manifest"] / "manifest.json").write_text(json.dumps(manifest))
    (cases["keys"] / "keys.enc").write_bytes(b"x" * 80)
    assert verify_backup(cases["flip"]).problems == ("hash_mismatch",)
    assert verify_backup(cases["truncate"]).problems == ("size_mismatch",)
    assert verify_backup(cases["missing"]).problems == ("missing_file",)
    assert verify_backup(cases["manifest"]).ok and verify_backup(cases["manifest"], PASS).problems == (
        "manifest_not_authentic",
    )  # corruption checks pass; tampering needs the passphrase
    assert verify_backup(cases["keys"]).problems == ("size_mismatch",) or verify_backup(cases["keys"]).problems == ("hash_mismatch",)
    assert verify_backup(folder, "wrong passphrase entirely").problems == ("bad_passphrase",)
    (folder / "manifest.json").write_text("not json")
    assert verify_backup(folder).problems == ("bad_manifest",)


def test_the_keys_come_back_only_with_the_recovery_passphrase(world, tmp_path):
    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    assert recover_keys(folder, PASS) == {**BUNDLE, "db:tasks.db": DB_KEYS["tasks.db"], "db:designation.db": DB_KEYS["designation.db"]}
    for wrong in ("wrong passphrase entirely", "", PASS + " "):
        with pytest.raises(BackupError) as e:
            recover_keys(folder, wrong)
        assert e.value.code == "bad_passphrase" and str(e.value) == "bad_passphrase"  # the same code every time, no hint


def test_backup_refuses_invalid_kdf_metadata_with_a_typed_error(world, tmp_path):
    world.build().close()  # initialise encrypted stores; these checks do not need a running Core
    folder = make_backup(world, tmp_path)
    path = folder / "manifest.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    for field, malformed in (("salt", []), ("salt", "AAAA"), ("n", 1), ("p", True)):
        payload = {**original, "kdf": {**original["kdf"], field: malformed}}
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert verify_backup(folder, PASS).problems == ("bad_manifest",)


@pytest.mark.parametrize("decoded", [b"[]", b'{"db:tasks.db": []}', b'{"db:tasks.db": ""}'])
def test_backup_refuses_wrong_decrypted_key_bundle_shape(world, tmp_path, monkeypatch, decoded):
    world.build().close()  # initialise encrypted stores; these checks do not need a running Core
    folder = make_backup(world, tmp_path)
    monkeypatch.setattr("atlas_core.backup.AESGCM.decrypt", lambda *_args: decoded)
    assert verify_backup(folder, PASS).problems == ("bad_passphrase",)


def test_a_weak_passphrase_a_full_disk_or_nothing_to_back_up_is_refused_before_anything_is_written(world, tmp_path, monkeypatch):
    a_core_with_a_finished_task(world)
    with pytest.raises(BackupError) as e:
        create_backup(world.tmp / "core", tmp_path / "b1", db_keys=DB_KEYS, keys=BUNDLE, passphrase="short")
    assert e.value.code == "weak_passphrase" and not (tmp_path / "b1").exists()
    monkeypatch.setattr("atlas_core.backup._free_bytes", lambda folder: 10)
    with pytest.raises(BackupError) as e2:
        make_backup(world, tmp_path)
    assert e2.value.code == "not_enough_space" and not list((tmp_path / "backups").iterdir())
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(BackupError) as e3:
        create_backup(empty, tmp_path / "b3", db_keys=DB_KEYS, keys=BUNDLE, passphrase=PASS)
    assert e3.value.code == "nothing_to_back_up"


def test_a_backup_never_changes_the_live_data_folder_and_never_overwrites_a_backup(world, tmp_path):
    a_core_with_a_finished_task(world)
    live = world.tmp / "core"
    before = {p.name: p.read_bytes() for p in live.iterdir() if p.is_file() and p.suffix in (".db", ".json")}
    folder = make_backup(world, tmp_path)
    assert {p.name: p.read_bytes() for p in live.iterdir() if p.is_file() and p.suffix in (".db", ".json")} == before
    with pytest.raises(BackupError) as e:
        make_backup(world, tmp_path)  # the same second, the same name
    assert e.value.code == "backup_exists" and verify_backup(folder).ok
    assert not [p for p in (tmp_path / "backups").iterdir() if p.name.startswith(".incomplete")]


def restored_core(world, target: Path, bundle: dict[str, str]) -> Core:
    """A replacement Mac: a new data folder, a NEW anchor and OS permission state, the keys recovered from the backup."""
    config = CoreConfig(
        data_dir=target,
        socket_path=world.sock,  # Core A is closed; the replacement Core takes its place
        task_key=bundle["db:tasks.db"],
        designation_key=bundle["db:designation.db"],
        documents_key=bundle["documents"],
        mail_key=bundle["mail"],
        anchor=InMemoryAnchor(),
        os_permissions=FakeOSPermissions(world.clock),
        clients=world.clients,
        manifest=world.manifest,
        model_record_key=b"k" * 32,
        runtime=world.runtime,
        documents=("documents", world.docs),
        open_bootstrap=True,
        clock=world.clock,
    )
    models = target / "models"  # the model folder is not backed up: the replacement Mac re-imports it from the signed manifest
    (models / "primary-1").mkdir(parents=True)
    (models / "primary-1" / "w.safetensors").write_bytes(b"w")
    ModelStore(models, world.manifest, b"k" * 32).import_model("primary-1")
    world.runtime.unload("primary-1")  # a replacement Mac has a fresh runtime; the old one still held the model from Core A
    core = Core(config)
    world.cores.append(core)
    return core


def test_the_restore_drill_a_replacement_mac_gets_its_tasks_back_but_no_grant_and_the_index_is_rebuilt(world, tmp_path):
    task_id, answer = a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    provisioned: dict[str, str] = {}
    target = tmp_path / "new-mac" / "core"
    report = restore_backup(folder, PASS, target, provision_keys=provisioned.update)
    assert report.grants_restored is False and set(provisioned) >= {"documents", "mail", "db:tasks.db"}
    assert report.rows["tasks.db"]["tasks"] == 1 and (target / "history" / "designation-history.db").exists() and not (target / "designation.db").exists()
    core = restored_core(world, target, provisioned)
    core.start()
    assert core.designation.lifecycle("documents") != "enabled"  # a restored backup never brings a permission back
    assert core.service.get(task_id)["task_id"] == task_id  # the task history is back
    withheld = json.dumps(core.service.answer(task_id), sort_keys=True)
    assert "1250.50" not in withheld and withheld != answer  # and with no grant its content is not served
    world.os = core.config.os_permissions  # the replacement Mac has its own OS permission state: the owner grants it again too
    world.enable(core, "documents")  # the owner turns the source on again: the one Get Started step
    world.wait_indexed(core)  # the index is rebuilt from the owner's own files
    assert "1250.50" not in json.dumps(
        core.service.answer(task_id), sort_keys=True
    )  # a new grant is a new identity: the old task stays withheld (the Stage 3 rule), nothing is resurrected
    fresh = world.client()
    view = fresh.run_question(*world.question("en-total"))  # a new question is answered from the rebuilt index
    assert "1250.50" in view["text"] and (target / "documents.db").exists()


def test_a_scheduled_backup_restores_the_task_but_does_not_restore_its_permission(world, tmp_path):
    task_id, answer = a_core_with_a_finished_task(world)
    destination = tmp_path / "scheduled"
    destination.mkdir()
    data = world.tmp / "core"
    engine = KeyedBackups(data, DB_KEYS, BUNDLE, lambda: PASS, NOW)
    schedule = BackupSchedule(data, engine, NOW, tz=UTC)
    schedule.configure({"destination": str(destination), "daily_hour": 3})
    BackupSchedule(data, engine, NOW, tz=UTC).tick()
    status = BackupSchedule(data, engine, NOW, tz=UTC).status()
    assert status["last_outcome"] == "backed_up" and status["verified_backups"] == 1
    (folder,) = destination.glob("atlas-backup-*")

    target = tmp_path / "restored"
    provisioned: dict[str, str] = {}
    report = restore_backup(folder, PASS, target, provision_keys=provisioned.update)
    assert not report.grants_restored and report.rows["tasks.db"]["tasks"] == 1
    core = restored_core(world, target, provisioned)
    core.start()
    assert core.service.get(task_id)["task_id"] == task_id
    assert core.designation.lifecycle("documents") != "enabled"
    withheld = json.dumps(core.service.answer(task_id), sort_keys=True)
    assert "1250.50" not in withheld and withheld != answer


def test_a_restore_goes_only_into_an_empty_place_and_a_failure_leaves_nothing_behind(world, tmp_path):
    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("the owner's file")
    with pytest.raises(BackupError) as e:
        restore_backup(folder, PASS, occupied, provision_keys=lambda keys: None)
    assert e.value.code == "target_not_empty" and [p.name for p in occupied.iterdir()] == ["keep.txt"]

    def boom(keys):
        raise OSError("keychain refused")

    fresh = tmp_path / "fresh"
    with pytest.raises(OSError):
        restore_backup(folder, PASS, fresh, provision_keys=boom)
    assert [p.name for p in fresh.iterdir()] == ["core.lock"]  # everything the restore made is removed except the folder lock, never unlinked
    existing_empty = tmp_path / "existing-empty"
    existing_empty.mkdir()
    with pytest.raises(OSError):
        restore_backup(folder, PASS, existing_empty, provision_keys=boom)
    assert [p.name for p in existing_empty.iterdir()] == ["core.lock"]  # left empty: only the folder lock, which is not data


def test_a_damaged_backup_is_never_restored_even_partly(world, tmp_path):
    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    data = bytearray((folder / "tasks.db").read_bytes())
    data[100] ^= 0x01
    (folder / "tasks.db").write_bytes(bytes(data))
    target = tmp_path / "t"
    with pytest.raises(BackupError) as e:
        restore_backup(folder, PASS, target, provision_keys=lambda keys: None)
    assert e.value.code == "hash_mismatch" and not target.exists()


def test_a_restore_drill_proves_a_backup_and_only_then_may_the_restricted_domains_be_designated(tmp_path):
    from datetime import timedelta

    from test_domains import DomainWorld

    from atlas_core.backup import DRILL_FILE, drill_passed, run_restore_drill

    (tmp_path / "src").mkdir()
    task_world = World(tmp_path / "src")
    try:
        a_core_with_a_finished_task(task_world)
        folder = make_backup(task_world, tmp_path)
    finally:
        task_world.close()
    (tmp_path / "dom").mkdir()
    world = DomainWorld(tmp_path / "dom")
    try:
        core = world.build()
        core.config.require_restore_drill = True
        core.start()
        core.tick()  # the Core re-reads the gate on every round
        assert (
            "finance" not in core.designation.designable() and "health" not in core.designation.designable() and "notes" in core.designation.designable()
        )  # held back until a drill passes
        assert run_restore_drill(
            folder, "wrong passphrase entirely", tmp_path / "scratch0", core.config.data_dir, core.config.clock
        ).code == "bad_passphrase" and not drill_passed(core.config.data_dir)
        assert (
            run_restore_drill(folder, PASS, tmp_path / "scratch1", core.config.data_dir, core.config.clock).ok and not (tmp_path / "scratch1").exists()
        )  # the drill cleans up what it made
        core.tick()
        assert {"finance", "health"} <= set(core.designation.designable())
        marker = core.config.data_dir / DRILL_FILE
        now = core.config.clock
        assert drill_passed(core.config.data_dir, now) and not drill_passed(core.config.data_dir, lambda: now() + timedelta(days=91))  # a drill goes stale
        marker.write_text("not json")
        assert drill_passed(core.config.data_dir, now) is False
    finally:
        world.close()


def test_restore_drill_preserves_an_owner_supplied_directory_and_refuses_a_nonempty_one(world, tmp_path):
    from atlas_core.backup import DRILL_FILE, run_restore_drill

    world.build().close()  # initialise encrypted stores; these checks do not need a running Core
    folder = make_backup(world, tmp_path)
    scratch = tmp_path / "owner-scratch"
    scratch.mkdir(mode=0o750)
    identity = scratch.stat()
    data_dir = world.tmp / "core"
    assert run_restore_drill(folder, PASS, scratch, data_dir).ok
    assert scratch.is_dir() and not list(scratch.iterdir())
    assert (scratch.stat().st_ino, scratch.stat().st_mode) == (identity.st_ino, identity.st_mode)
    marker = data_dir / DRILL_FILE
    before = marker.read_bytes()
    existing = scratch / "keep.txt"
    existing.write_text("owner file", encoding="utf-8")
    assert run_restore_drill(folder, PASS, scratch, data_dir).code == "target_not_empty"
    assert existing.read_text(encoding="utf-8") == "owner file"
    assert marker.read_bytes() == before


def test_the_owners_own_edits_and_the_action_audit_are_backed_up_and_come_back_intact(tmp_path):
    from test_operations_api import NOTE, OpsWorld

    from atlas_core.actions import AuditFile
    from atlas_core.recordstore import RecordStore

    (tmp_path / "a").mkdir()
    world = OpsWorld(tmp_path / "a")
    core = world.build()
    core.start()
    world.client().act("notes.create", NOTE)
    world.client().act("notes.edit", {"id": "n1", "expected_version": 1, "fields": {"text": "Renew it before March."}})
    keys = {"tasks.db": KEY + "t", "designation.db": KEY + "d", "edits.db": KEY + "e"}
    folder = create_backup(world.tmp / "core", tmp_path / "backups", db_keys=keys, keys=BUNDLE, passphrase=PASS, clock=NOW)
    manifest = json.loads((folder / "manifest.json").read_text())
    assert {"edits.db", "actions-audit.jsonl"} <= set(manifest["files"]) and "identity.key" not in manifest["files"] and "devices.json" not in manifest["files"]
    assert b"Renew it" not in (folder / "edits.db").read_bytes() and verify_backup(folder, PASS).authenticated
    world.close()
    provisioned: dict[str, str] = {}
    target = tmp_path / "new" / "core"
    report = restore_backup(folder, PASS, target, provision_keys=provisioned.update)
    assert report.rows["edits.db"]["records"] == 1 and set(report.files) >= {"tasks.db", "edits.db", "actions-audit.jsonl"}
    store = RecordStore(target / "edits.db", provisioned["db:edits.db"], frozenset({"notes"}))
    try:
        got = store.get("n1")
        assert (
            got.version == 2 and got.record.fields["text"] == "Renew it before March." and [h["op"] for h in store.history("n1")] == ["create", "update"]
        )  # the content and its history
    finally:
        store.close()
    restored_audit = AuditFile(target / "actions-audit.jsonl").load()
    assert restored_audit is not None and len(restored_audit) == 2  # the chain verifies and continues


# --- audit round: ATLAS-BACKUP-034/035/036/037/071 -------------------------------------------------------------------------------------------------


def _rewrite_manifest(folder, edit):
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    edit(manifest)
    path.write_text(json.dumps(manifest))


def test_a_hostile_manifest_cannot_make_the_verifier_read_outside_the_backup_folder(world, tmp_path):
    """ATLAS-BACKUP-034: names are checked against the fixed allowlist before any file is opened; a link inside the backup is never followed; malformed entries are a code, not a crash."""
    a_core_with_a_finished_task(world)
    original = make_backup(world, tmp_path)
    outside = tmp_path / "outside-sentinel.txt"
    outside.write_text("secret")
    opened: list[str] = []
    real = Path.stat

    def spy(self, *a, **k):
        opened.append(str(self))
        return real(self, *a, **k)

    for bad in ("../outside-sentinel.txt", str(outside), "sub/tasks.db", 7):
        copy = tmp_path / f"h-{abs(hash(str(bad)))}"
        shutil.copytree(original, copy)
        _rewrite_manifest(copy, lambda m, bad=bad: m["files"].__setitem__(bad, {"size": 6, "sha256": "0" * 64}))
        Path.stat = spy
        try:
            assert verify_backup(copy).problems == ("bad_manifest",)
        finally:
            Path.stat = real
        assert not any("outside-sentinel" in p for p in opened)
    for entry in (
        "string",
        None,
        {"size": "6", "sha256": "0" * 64},
        {"size": 6, "sha256": "zz"},
        {"size": -1, "sha256": "0" * 64},
        {"size": True, "sha256": "0" * 64},
    ):
        copy = tmp_path / f"e-{abs(hash(str(entry)))}"
        shutil.copytree(original, copy)
        _rewrite_manifest(copy, lambda m, entry=entry: m["files"].__setitem__("tasks.db", entry))
        assert verify_backup(copy).problems == ("bad_manifest",)
    linked = tmp_path / "linked"
    shutil.copytree(original, linked)
    (linked / "tasks.db").unlink()
    (linked / "tasks.db").symlink_to(outside)
    assert verify_backup(linked).problems == ("missing_file",)  # a link is not a backup file


def test_a_restore_never_writes_through_a_symlinked_target(world, tmp_path):
    """ATLAS-BACKUP-035: a target that is a link to an empty directory is refused, and the destination of the link stays untouched."""
    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    real_dir, link = tmp_path / "elsewhere", tmp_path / "target-link"
    real_dir.mkdir()
    link.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(BackupError) as refused:
        restore_backup(folder, PASS, link, provision_keys=lambda keys: None)
    assert refused.value.code == "target_not_empty" and list(real_dir.iterdir()) == [] and link.is_symlink()


def test_a_backup_file_swapped_after_verification_is_caught_and_nothing_is_left_or_provisioned(world, tmp_path, monkeypatch):
    """ATLAS-BACKUP-036: the bytes copied are hashed against the authenticated manifest, plain files included; a mismatch removes what the call created and provisions no key."""
    from atlas_core import backup as backup_module

    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    target, provisioned = tmp_path / "restore-swap", []
    real_verify = backup_module.verify_backup

    def swap_after_verify(*args, **kwargs):
        result = real_verify(*args, **kwargs)
        for name in ("clients.json", "actions-audit.jsonl"):
            if (folder / name).exists():
                (folder / name).write_text('{"swapped": true}')
        victim = folder / "tasks.db"
        victim.write_bytes(victim.read_bytes()[:-1] + bytes([victim.read_bytes()[-1] ^ 1]))  # same size, one bit changed
        return result

    monkeypatch.setattr(backup_module, "verify_backup", swap_after_verify)
    with pytest.raises(BackupError) as refused:
        restore_backup(folder, PASS, target, provision_keys=provisioned.append)
    assert refused.value.code == "hash_mismatch" and provisioned == [] and _empty(target)


def test_a_restore_drill_marker_that_is_naive_future_or_malformed_does_not_pass_the_gate(tmp_path):
    """ATLAS-BACKUP-037: every malformed, future or inconsistent marker is False, never an exception."""
    from atlas_core.backup import DRILL_FILE, drill_passed

    now = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)
    good = {"manifest_sha256": "a" * 64, "at": now.isoformat()}

    def check(marker, expected):
        (tmp_path / DRILL_FILE).write_text(json.dumps(marker))
        assert drill_passed(tmp_path, lambda: now) is expected

    check(good, True)
    check({**good, "at": "2026-11-23T03:00:00"}, False)  # naive
    check({**good, "at": (now.replace(year=2027)).isoformat()}, False)  # future
    check({**good, "at": "2026-01-01T00:00:00+00:00"}, False)  # stale
    check({"at": good["at"]}, False)  # no hash
    check({**good, "manifest_sha256": "nothex"}, False)
    check({**good, "at": 5}, False)
    check([], False)


def test_a_restore_leaves_no_active_device_the_owner_cannot_see_or_revoke(world, tmp_path):
    """ATLAS-BACKUP-071: devices pair again after a restore, so restored non-owner clients are revoked; the owner stays."""
    a_core_with_a_finished_task(world)
    clients = world.tmp / "core" / "clients.json"
    clients.write_text(
        json.dumps(
            {
                "owner-1": {"key": "AA==", "owner": True, "revoked": False},
                "phone-1": {"key": "AA==", "owner": False, "revoked": False},
                "phone-2": {"key": "AA==", "owner": False, "revoked": False},
            }
        )
    )
    folder = make_backup(world, tmp_path)
    report = restore_backup(folder, PASS, tmp_path / "restored", provision_keys=lambda keys: None)
    rows = json.loads((report.target / "clients.json").read_text())
    assert rows["owner-1"]["revoked"] is False and rows["phone-1"]["revoked"] is True and rows["phone-2"]["revoked"] is True


def test_a_restore_whose_key_staging_fails_leaves_no_files_and_the_working_keys_in_place(world, tmp_path):
    """MAC-17 end to end: the Keychain step fails before its commit point; the restored files are removed and the working keys untouched."""
    from test_maintenance import GONE, _Items

    from atlas_core.maintenance import provision_staged

    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    before = {"atlas-task-store": "the-working-task-key", "atlas-designation-store": "the-working-designation-key", "atlas-installation": GONE}
    items = _Items(before, fail_write_at=3)
    target = tmp_path / "restored"
    with pytest.raises(OSError):
        restore_backup(folder, PASS, target, provision_keys=lambda bundle: provision_staged(items, bundle, target))
    assert items.live() == before and _empty(target)


def _empty(folder: Path) -> bool:
    """Nothing restored is left: the folder is absent or holds only its folder lock, which is never unlinked and is not data."""
    return not folder.exists() or [p.name for p in folder.iterdir()] == ["core.lock"]


def test_a_failed_restore_never_unlinks_the_folder_lock_it_holds(world, tmp_path):
    """MAC-17 (review 6096381812): cleanup after a failure removes what the restore made but never the lock file's name while its
    descriptor holds the inode, for a new and for an existing target. The lock file afterwards is the very file the restore held, so no
    Core could have locked a different file at the same path during the cleanup, and the folder can be started or restored again."""
    from atlas_core.app import acquire_data_dir

    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    for target in (tmp_path / "new-target", tmp_path / "existing-target"):
        if target.name.startswith("existing"):
            target.mkdir()
        held = {}

        def fail(bundle, target=target, held=held):
            held["inode"] = (target / "core.lock").stat().st_ino
            raise OSError("keychain refused")

        with pytest.raises(OSError):
            restore_backup(folder, PASS, target, provision_keys=fail)
        assert _empty(target) and (target / "core.lock").stat().st_ino == held["inode"]
        os.close(acquire_data_dir(target))  # free again, on the same file


def _reopen(folder: Path, key: str, task_id: str) -> str:
    from atlas_core.tasks import TaskStore

    store = TaskStore(folder / "tasks.db", key)
    try:
        return store.record(task_id)["state"]
    finally:
        store.close()


def test_a_restore_into_a_second_folder_never_orphans_the_working_installation(world, tmp_path):
    """MAC-17, two data folders. The keys are account-wide (one owner, one installation), so while the working folder still holds its
    files a restore into another folder is refused before any key is written: its copied files are removed and the working installation
    reopens under its own keys. Once that folder is retired, a restore into the second folder interrupted after its commit point is
    completed by the next start of either folder (the journal is account-wide), and the restored installation reopens under its keys."""
    from test_maintenance import _Items

    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    task_id, _answer = a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    working, target = world.tmp / "core", tmp_path / "restored"
    world.close()
    items = _Items({"atlas-task-store": DB_KEYS["tasks.db"], "atlas-designation-store": DB_KEYS["designation.db"]})
    keyrestore.verify_owner(items, working)  # the working installation's start records that it owns the live keys

    with pytest.raises(keyrestore.KeyRestoreError, match="another_installation"):
        restore_backup(folder, PASS, target, provision_keys=lambda bundle: provision_staged(items, bundle, target))
    assert _empty(target) and not any(k.startswith("atlas-staged-") for k in items.store)
    assert keyrestore.recover(items) == "none" and _reopen(working, items.store["atlas-task-store"], task_id) == "completed"

    retired = working.with_name("core-retired")
    working.rename(retired)  # the owner retires the old folder (it no longer holds files at the owned path)
    items.fail_write_at = items.writes + 6  # 1 journal, 2-4 staged, 5 commit point: the 6th write is the first promotion
    with pytest.raises(keyrestore.KeyCommitIncomplete):
        restore_backup(folder, PASS, target, provision_keys=lambda bundle: provision_staged(items, bundle, target))
    assert (target / "tasks.db").exists()  # past the commit point the restored files are kept
    items.fail_write_at = None
    assert keyrestore.recover(items) == "completed"  # a start of any folder finishes it
    assert items.live()["atlas-installation"] == str(target.resolve()) and "atlas-restore-journal" not in items.store
    assert _reopen(target, items.store["atlas-task-store"], task_id) == "completed"


def test_a_commit_point_whose_write_succeeded_but_could_not_be_confirmed_keeps_the_restored_files(world, tmp_path):
    """MAC-17: the write of the `committing` journal reaches the Keychain but its read-back fails. The commit point may have persisted, so the
    restore re-reads the journal under the lock, keeps the restored folder (never removes files the keys are about to protect), and the next
    start completes the keys and reopens the restored installation."""
    from test_maintenance import GONE, _Items

    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    class UnconfirmedCommit(_Items):
        garbled = False

        def read(self, service):
            value = super().read(service)
            if service == "atlas-restore-journal" and value and '"committing"' in value and not self.garbled:
                self.garbled = True  # the one read-back right after the commit-point write
                return "unreadable"
            return value

    task_id, _answer = a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    items, target = UnconfirmedCommit({"atlas-task-store": "the-old-task-key", "atlas-installation": GONE}), tmp_path / "restored"
    with pytest.raises(keyrestore.KeyCommitIncomplete, match="commit_unconfirmed"):
        restore_backup(folder, PASS, target, provision_keys=lambda bundle: provision_staged(items, bundle, target))
    assert (target / "tasks.db").exists() and items.store["atlas-task-store"] == "the-old-task-key"
    keys = keyrestore.open_keys(items, target, None, lambda: items.store["atlas-task-store"])  # the next start, under the lock
    assert keys == DB_KEYS["tasks.db"] and items.live()["atlas-installation"] == str(target.resolve())
    assert _reopen(target, keys, task_id) == "completed"


def test_a_restore_interrupted_after_its_commit_point_is_completed_and_the_installation_reopens(world, tmp_path):
    """MAC-17 end to end: a Keychain write fails after the commit point. The restored files stay; the next start's recovery completes the
    keys; and the restored task store opens with the key now in the Keychain, with the finished task in it."""
    from test_maintenance import GONE, _Items

    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    task_id, _answer = a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    items = _Items({"atlas-task-store": "the-old-task-key", "atlas-installation": GONE}, fail_write_at=6)  # 1 journal, 2-4 staged, 5 commit point
    target = tmp_path / "restored"
    with pytest.raises(keyrestore.KeyCommitIncomplete):
        restore_backup(folder, PASS, target, provision_keys=lambda bundle: provision_staged(items, bundle, target))
    assert (target / "tasks.db").exists()  # past the commit point the restored files are kept
    items.fail_write_at = None
    assert keyrestore.recover(items) == "completed"
    assert items.store["atlas-task-store"] == DB_KEYS["tasks.db"] and items.store["atlas-designation-store"] == DB_KEYS["designation.db"]
    assert _reopen(target, items.store["atlas-task-store"], task_id) == "completed"


def test_a_started_core_between_its_key_read_and_its_first_store_keeps_its_keys_from_any_restore(world, tmp_path):
    """MAC-17, the production startup boundary: a Core takes its folder lock (app.acquire_data_dir) before reading its keys and holds it for
    its life. Just after its key read, before any store exists, its folder is still empty, yet it is in use: a restore into another folder is
    refused before any file is copied or key written, and another folder's start cannot take the keys over. Once that Core is gone and its
    folder still empty, a new folder may take over."""
    from test_maintenance import _Items

    from atlas_core import keyrestore
    from atlas_core.app import acquire_data_dir
    from atlas_core.maintenance import provision_staged

    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    starting, target, other = tmp_path / "starting", tmp_path / "restored", tmp_path / "other"
    items = _Items({"atlas-task-store": "the-starting-core-key"})
    held = acquire_data_dir(starting)  # what serve does first
    try:
        keyrestore.open_keys(items, starting, None, lambda: items.read("atlas-task-store"))  # its key read; no store opened yet
        assert sorted(p.name for p in starting.iterdir()) == ["core.lock"]
        before = dict(items.store)
        with pytest.raises(keyrestore.KeyRestoreError, match="another_installation"):
            restore_backup(folder, PASS, target, provision_keys=lambda bundle: provision_staged(items, bundle, target))
        assert items.store == before and _empty(target)
        other.mkdir()
        with pytest.raises(keyrestore.KeyRestoreError, match="not_owner"):
            keyrestore.open_keys(items, other, None, lambda: None)
    finally:
        os.close(held)
    keyrestore.open_keys(items, other, None, lambda: None)  # the starting Core is gone and its folder holds nothing: the new folder takes over
    assert items.store["atlas-installation"] == str(other.resolve())


def test_no_core_can_start_on_a_partly_restored_folder(world, tmp_path):
    """MAC-17: the restore reserves its target's folder lock before copying the first file and keeps it until the keys are active. A real Core
    started against the target meanwhile (after the files are copied, before the keys are installed) exits busy without touching it; once the
    restore has finished, the reservation is gone."""
    import subprocess
    import sys

    from test_maintenance import GONE, _Items

    from atlas_core.app import CoreAlreadyRunning, acquire_data_dir
    from atlas_core.maintenance import provision_staged
    from atlas_core.serve import EXIT_BUSY

    a_core_with_a_finished_task(world)
    folder = make_backup(world, tmp_path)
    target, items, seen = tmp_path / "restored", _Items({"atlas-installation": GONE}), {}
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}

    def provision(bundle):
        seen["files"] = sorted(p.name for p in target.iterdir())
        with pytest.raises(CoreAlreadyRunning):
            acquire_data_dir(target)
        start = [
            sys.executable,
            "-m",
            "atlas_core.serve",
            "--data-dir",
            str(target),
            "--socket",
            str(tmp_path / "s"),
            "--config-factory",
            "core_factory:keychain_locked",
            "--allow-custom-factory",
        ]
        seen["exit"] = subprocess.run(start, input=b"a-valid-looking-code-0123456789\n", capture_output=True, timeout=30, env=env, check=False).returncode
        provision_staged(items, bundle, target)

    restore_backup(folder, PASS, target, provision_keys=provision)
    assert "tasks.db" in seen["files"] and seen["exit"] == EXIT_BUSY
    os.close(acquire_data_dir(target))  # released once the restore returned


def test_an_action_key_replayed_after_a_restore_never_runs_its_action_again(tmp_path):
    """ATLAS-ACT-019 across backup and restore: the Action Gateway's content-free intent/outcome journal and approval journal are in the backup, so
    on a restored Core (a different installation, started from the restored folder) replaying an executed action's idempotency key returns the
    recorded outcome and runs nothing: the approved invitation is not sent again (not even re-offered for approval), the create is not run again,
    the receipts list is the same, and the restored change can still be undone exactly once."""
    from test_operations_api import NOTE, OpsWorld

    from atlas_core import contracts

    (tmp_path / "a").mkdir()
    world = OpsWorld(tmp_path / "a")
    world.build().start()
    owner = world.client()
    made = owner.act("notes.create", NOTE, idempotency_key="note-create-1")
    invitation = {"to": "alex@example.invalid", "event": "e1"}
    asked = owner.act("calendar.send_invitation", invitation, idempotency_key="invite-0001")
    assert owner.approve(asked["approval_id"]) is True
    sent = owner.act("calendar.send_invitation", invitation, idempotency_key="invite-0001", approval_id=asked["approval_id"])
    assert (made["status"], sent["status"]) == ("done", "done") and world.sent == [invitation]
    before = owner.action_receipts()
    keys = {"tasks.db": KEY + "t", "designation.db": KEY + "d", "edits.db": KEY + "e"}
    folder = create_backup(world.tmp / "core", tmp_path / "backups", db_keys=keys, keys=BUNDLE, passphrase=PASS, clock=NOW)
    world.close()

    provisioned: dict[str, str] = {}
    report = restore_backup(folder, PASS, tmp_path / "b" / "core", provision_keys=provisioned.update)
    restored = OpsWorld(tmp_path / "b", edits_key=provisioned["db:edits.db"])
    core = restored.build()
    core.start()
    try:
        owner = restored.client()
        resent = owner.act("calendar.send_invitation", invitation, idempotency_key="invite-0001")
        assert (resent["status"], resent["action_id"]) == ("done", sent["action_id"]) and restored.sent == []  # recorded, not sent or re-offered
        reused = owner.act("calendar.send_invitation", invitation, idempotency_key="invite-0002", approval_id=asked["approval_id"])
        assert reused["status"] == "needs_approval" and restored.sent == []  # the used approval stays used
        replay = owner.act("notes.create", NOTE, idempotency_key="note-create-1")
        assert (replay["status"], replay["action_id"]) == ("done", made["action_id"]) and len(core.edits.in_domain("notes")) == 1
        listed = owner.action_receipts()
        contracts.validate("ActionReceiptList", {"receipts": listed}, "1.1")
        assert [(r["idempotency_key"], r["status"], r["action_id"], r["undo"]) for r in listed] == [
            (r["idempotency_key"], r["status"], r["action_id"], r["undo"]) for r in before
        ]
        assert owner.undo(made["action_id"])["code"] == "undone" and owner.undo(made["action_id"])["code"] == "already_undone"
        assert core.edits.in_domain("notes") == []
    finally:
        restored.close()
    manifest = json.loads((folder / "manifest.json").read_text())  # the journals are in the inventory, restored, and hold no payload content
    assert {"actions-idempotency.jsonl", "actions-approvals.jsonl"} <= set(manifest["files"]) & set(report.files)
    assert b"alex@example.invalid" not in (folder / "actions-idempotency.jsonl").read_bytes() + (folder / "actions-approvals.jsonl").read_bytes()
