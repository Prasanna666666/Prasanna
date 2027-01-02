"""Portable owner workflow: preview a selected Library export, save the exact list, reopen and undo."""

from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest
from kit.db import connect
from test_first_use_workflow import _api
from test_operations_api import OpsWorld
from test_trip_preparation import TRIP, action

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.legacy_vault import seal_legacy_vault
from atlas_core.packing import PACKING_SECTIONS

PREVIEW = "/v1/travel/packing-import/preview"
RECORDS = "/v1/records/travel"
PLACE, DAY = "Synthetic Lisbon", "2026-12-01"
OLD_KEY = "ef" * 32
OLD_SCHEMA = "CREATE TABLE trip_items(id INTEGER PRIMARY KEY, trip TEXT NOT NULL, section TEXT NOT NULL, text TEXT NOT NULL, done INTEGER NOT NULL, pos INTEGER NOT NULL)"


def export(path, *, key=None, malformed=False):
    selected = hashlib.sha256(f"{PLACE.casefold()}|{DAY}".encode()).hexdigest()[:16]
    db = connect(path, key) if key else sqlite3.connect(path)
    try:
        db.execute(OLD_SCHEMA)
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        rows = [(selected, PACKING_SECTIONS[i % len(PACKING_SECTIONS)], f"Synthetic item {i}", i % 2, i) for i in range(23)]
        rows.append(("othertrip", "Money", "Do not disclose this unrelated checklist", 1, 0))
        if malformed:
            rows.append((selected, "Undefined/Invalid", "Do not partially import", 0, 99))
        db.executemany("INSERT INTO trip_items(trip,section,text,done,pos) VALUES(?,?,?,?,?)", rows)
        db.commit()
    finally:
        db.close()
    return path


def test_preview_sealed_library_uses_saved_database_key_and_never_activates_a_source(tmp_path, caplog):
    original = export(tmp_path / "offline.db", key=OLD_KEY)
    vault = tmp_path / "offline.atlasvault"
    phrase = "synthetic owner's packing vault phrase"
    seal_legacy_vault(original, vault, phrase, OLD_KEY)
    before = (original.read_bytes(), vault.read_bytes())
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        request = {"path": str(vault), "place": PLACE, "start": DAY, "vault_passphrase": phrase}
        refused = call("POST", PREVIEW, request | {"vault_passphrase": "wrong synthetic vault passphrase"})
        assert refused["reason"] == "vault_authentication_failed" and not refused["checklist"]
        response = call("POST", PREVIEW, request)
        assert (response["status"], response["item_count"], response["packed_count"]) == ("ready", 23, 11)
        assert "Do not disclose" not in response["checklist"]
        assert phrase not in json.dumps(response) and OLD_KEY not in json.dumps(response)
        assert call("POST", PREVIEW, request | {"key": OLD_KEY}, status=400)["code"] == "invalid_request"
        body = json.dumps(request).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", PREVIEW, body, world.clock(), version="1.1")
        denied = core.api.handle(Request("POST", PREVIEW, headers, body))
        assert denied.status == 403 and "Synthetic item" not in denied.body.decode()
        assert call("GET", RECORDS)["records"] == []
        assert (original.read_bytes(), vault.read_bytes()) == before
        assert phrase not in caplog.text and OLD_KEY not in caplog.text
    finally:
        world.close()


def test_preview_only_selected_list_then_versioned_save_preserves_packed_section_order_and_undo(tmp_path):
    original = export(tmp_path / "offline.db", key=OLD_KEY)
    before, mtime = original.read_bytes(), original.stat().st_mtime_ns
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert action(world, core, "travel.create", TRIP, "make-packing-trip")[1]["status"] == "done"
        call = _api(world, core)
        [prior] = call("GET", RECORDS)["records"]
        assert "packing_checklist" not in prior["fields"]
        preview_request = {"path": str(original), "place": PLACE, "start": DAY, "key": OLD_KEY}
        assert call("POST", PREVIEW, preview_request | {"key": "de" * 32})["reason"] == "wrong_key"
        assert call("POST", PREVIEW, preview_request | {"start": "2026-12-02"})["status"] == "no_matching_trip"
        checked = call("POST", PREVIEW, preview_request)
        assert (checked["status"], checked["item_count"], checked["packed_count"]) == ("ready", 23, 11)
        expected = "\n".join(f"{i % 2}\t{PACKING_SECTIONS[i % len(PACKING_SECTIONS)]}\tSynthetic item {i}" for i in range(23))
        assert checked["checklist"] == expected
        assert call("GET", RECORDS)["records"] == [prior]  # preview never writes
        # The paired phone cannot read the local legacy file or the migrated private packing fields.
        body = json.dumps(preview_request).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", PREVIEW, body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", PREVIEW, headers, body)).status == 403
        write = {"id": prior["id"], "expected_version": prior["version"], "fields": {"packing_checklist": expected}}
        _, outcome = action(world, core, "travel.edit", write, "save-legacy-checklist")
        assert outcome["status"] == "done"
        assert action(world, core, "travel.edit", write, "stale-legacy-checklist")[1]["code"] == "conflict"
        assert core.close()
        core = world.build()
        call = _api(world, core)
        [saved] = call("GET", RECORDS)["records"]
        assert saved["fields"] == {**prior["fields"], "packing_checklist": expected}
        phone_headers = sign_request(world.device_key, "phone-device-0001", "GET", RECORDS, b"", world.clock(), version="1.1")
        phone = core.api.handle(Request("GET", RECORDS, phone_headers))
        assert phone.status == 200 and "packing_checklist" not in phone.body.decode()
        assert call("POST", "/v1/actions/undo", {"action_id": outcome["action_id"]})["status"] == "done"
        [after_undo] = call("GET", RECORDS)["records"]
        assert after_undo["fields"] == prior["fields"] and after_undo["version"] > saved["version"]
        assert original.read_bytes() == before and original.stat().st_mtime_ns == mtime
    finally:
        world.close()


def test_refuse_all_instead_of_truncating_the_old_list_on_unsupported_content(tmp_path):
    original = export(tmp_path / "bad.db", malformed=True)
    world = OpsWorld(tmp_path)
    try:
        call = _api(world, world.build())
        checked = call("POST", PREVIEW, {"path": str(original), "place": PLACE, "start": DAY})
        assert checked == {"status": "refused", "reason": "unmappable_checklist", "item_count": 0, "packed_count": 0, "checklist": ""}
        assert call("GET", RECORDS)["records"] == []
    finally:
        world.close()


def test_packing_history_and_content_rollback_if_the_actual_written_checklist_does_not_match(tmp_path, monkeypatch):
    from conftest import KEY

    from atlas_core.records import Record
    from atlas_core.recordstore import RecordStore, StoreError

    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"travel"}))
    try:
        record = Record(TRIP["id"], "travel", TRIP["date"], TRIP["title"], TRIP["fields"])
        store.create(record)
        real = store._write_rows

        def write_changed_row(*args):
            seq = real(*args)
            store._conn.execute("UPDATE records SET fields=? WHERE record_id=?", (json.dumps(record.fields), record.record_id))
            return seq

        monkeypatch.setattr(store, "_write_rows", write_changed_row)
        with pytest.raises(StoreError, match="conflict"):
            store.update(record.record_id, 1, fields={"packing_checklist": "1\tDocuments\tSynthetic passport"})
        assert store.get(record.record_id).record == record
        assert [row["version"] for row in store.history(record.record_id)] == [1]
    finally:
        store.close()


def test_packing_preview_does_not_read_or_deliver_after_shutdown_starts(tmp_path, monkeypatch):
    original = export(tmp_path / "offline.db")
    world = OpsWorld(tmp_path)
    core = world.build()
    api = core.api
    call = _api(world, core)
    request = {"path": str(original), "place": PLACE, "start": DAY}
    preview = api._service.preview_legacy_packing
    reply = api._reply
    opened = []

    def observe(body):
        opened.append(True)
        return preview(body)

    def closing_at_delivery(status, body, contract, version="1.0"):
        response = reply(status, body, contract, version)
        if contract == "TripPackingImportPreview":
            assert "Synthetic item" in body["checklist"]
            api._closing.set()
        return response

    monkeypatch.setattr(api._service, "preview_legacy_packing", observe)
    monkeypatch.setattr(api, "_reply", closing_at_delivery)
    try:
        api._closing.set()
        assert call("POST", PREVIEW, request, status=403)["code"] == "forbidden"
        assert opened == []
        api._closing.clear()
        refused = call("POST", PREVIEW, request, status=403)
        assert refused["code"] == "forbidden" and "Synthetic item" not in repr(refused)
        assert opened == [True]
    finally:
        api._closing.clear()
        world.close()
