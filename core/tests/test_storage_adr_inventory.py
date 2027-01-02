"""The engineering ADR distinguishes recoverable stores, derived data and secrets."""

from pathlib import Path

from atlas_core import backup, host, maintenance

ADR = Path(__file__).resolve().parents[1] / "docs" / "ADR_STORAGE_KEYS.md"


def test_storage_adr_tracks_all_keyed_stores_and_current_backup_permissions():
    text = ADR.read_text()
    assert all(name in text for name in host.KEY_NAMES)
    assert all(name in text for name in set(backup.DB_FILES) | set(backup.PLAIN_FILES))
    assert dict(maintenance.KEY_ITEMS).keys() == set(backup.DB_FILES)
    assert "designation.db" not in backup.LIVE_DBS
    assert maintenance.KEY_ITEMS["memory.db"] == "memory-store"
    assert "memory.db" in backup.LIVE_DBS and "memory-store" not in maintenance.BUNDLE_ITEMS.values()
    assert "Excluded by default" in text and "explicit saved-memory backup option" in text
    assert maintenance.BUNDLE_ITEMS["model_record"] == "model-record"
    assert "does not promise one global transaction" in text and "native filevault reboot" in text.casefold()
    assert "not approval of an external backup" in text


def test_backup_inventory_discloses_what_will_not_be_restored_as_permission():
    from atlas_core.contracts import validate

    rows = backup.storage_inventory()
    modes = {row["area"]: row["mode"] for row in rows}
    assert modes["access_history"] == modes["public_identity_and_action_journals"] == "audit_only"
    assert modes["governed_memory"] == modes["pairing_and_connector_secrets"] == "not_copied"
    assert modes["finance_records"] == modes["health_records"] == "restored_encrypted"
    assert len(modes) == len(rows)
    validate(
        "BackupStatus",
        {
            "destination": None,
            "destination_state": "not_set",
            "daily_hour": None,
            "keep": 7,
            "verified_backups": 0,
            "latest_verified_at": None,
            "last_outcome": None,
            "last_outcome_at": None,
            "storage_inventory": rows,
        },
        "1.1",
    )
