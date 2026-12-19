from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from kit.db import connect

from atlas_core import device_backup
from atlas_core.backup import create_backup, recover_keys, restore_backup, verify_backup
from atlas_core.devices import CoreIdentity, DeviceDirectory
from atlas_core.identity import ClientRegistry

CLOCK = datetime(2026, 12, 18, 19, tzinfo=UTC)
PASSPHRASE = "synthetic history preservation phrase"
DB_KEY = "11" * 32
OWNER = "previous-mac-0001"
PHONE = "synthetic-device-0001"
LABEL = "private device display name"


def _installation(tmp_path):
    current = tmp_path / "source"
    current.mkdir(mode=0o700)
    with connect(current / "tasks.db", DB_KEY) as db:
        db.execute("CREATE TABLE example_tasks(id TEXT)")
        db.execute("INSERT INTO example_tasks VALUES ('existing')")
    owner = CoreIdentity(current / "identity.key")
    phone = CoreIdentity(current / "fake-device.key")
    clients = ClientRegistry(path=current / "clients.json")
    clients.register(OWNER, owner.public_key, owner=True)
    devices = DeviceDirectory(clients, owner, current / "devices.json", lambda: CLOCK)
    offer = devices.open_offer(OWNER)
    devices.pair(offer.code, PHONE, LABEL, phone.public_key, "synthetic-proof-nonce")
    (current / device_backup.PUBLIC_CORE).write_text(owner.fingerprint)
    return current, owner, phone


def _backup(source, destination, history=None):
    keys = {} if history is None else {device_backup.KEY_LABEL: history}
    return create_backup(source, destination, db_keys={"tasks.db": DB_KEY}, keys=keys, passphrase=PASSPHRASE, clock=lambda: CLOCK)


def test_paired_device_history_is_encrypted_and_survives_two_replacements_without_restoring_trust(tmp_path):
    current, old_core, _ = _installation(tmp_path)
    packed = _backup(current, tmp_path / "backups")
    assert verify_backup(packed).archived_device_count is None
    assert verify_backup(packed, PASSPHRASE).archived_device_count == 1
    assert not (packed / "identity.key").exists() and not (packed / "devices.json").exists()
    assert all(LABEL.encode() not in item.read_bytes() for item in packed.iterdir())
    first = tmp_path / "replacement"
    provisioned = {}
    report = restore_backup(packed, PASSPHRASE, first, provision_keys=provisioned.update, reenrol_owner=True)
    assert report.grants_restored is False
    assert not (first / "devices.json").exists() and not (first / "identity.key").exists()
    assert not ClientRegistry(path=first / "clients.json").is_active(PHONE)
    assert not ClientRegistry(path=first / "clients.json").is_active(OWNER)
    restored = device_backup.retained_value(first, lambda: provisioned.get(device_backup.KEY_LABEL))
    assert json.loads(restored)[0]["core_fingerprint"] == old_core.fingerprint
    assert LABEL in restored
    second_archive = _backup(first, tmp_path / "second-backup", restored)
    assert recover_keys(second_archive, PASSPHRASE)[device_backup.KEY_LABEL] == restored
    second = tmp_path / "second-replacement"
    second_keys = {}
    restore_backup(second_archive, PASSPHRASE, second, provision_keys=second_keys.update, reenrol_owner=True)
    assert device_backup.retained_value(second, lambda: second_keys.get(device_backup.KEY_LABEL)) == restored
    assert not ClientRegistry(path=second / "clients.json").is_active(PHONE)


def test_missing_or_changed_history_anchor_never_reads_or_adopts_unrelated_keychain_metadata(tmp_path):
    current = tmp_path / "unrelated"
    current.mkdir(mode=0o700)
    assert device_backup.retained_value(current, lambda: pytest.fail("unrelated device history read")) is None
    (current / device_backup.MARKER).write_text("a" * 64)
    with pytest.raises(ValueError):
        device_backup.retained_value(current, lambda: None)
