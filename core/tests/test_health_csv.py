"""A selected Health CSV is local, owner-only, and either imports atomically or not at all."""

import json
from datetime import UTC, datetime

import pytest
from conftest import KEY
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

CLIENT = "client-mac-0001"
PATH = "/v1/health/import-csv"
HEADER = "observed_at,measure,unit,value,basis\n"
FIRST = '2026-10-12T08:00:00+00:00,"Weight, morning",kg,63.125,measured\n'
SECOND = '2026-10-13T10:00:00+02:00,"Weight, morning",kg,63.75,estimated\n'


@pytest.fixture
def health(tmp_path):
    world = DomainWorld(tmp_path)
    store_path, store_key = tmp_path / "health.sqlite", KEY + "csv"
    store = RecordStore(store_path, store_key, frozenset({"health"}))
    source = StoredRecords(store, "health")
    world.sources["health"] = source
    core = world.build()
    try:
        yield world, core, source, store_path, store_key
    finally:
        world.close()
        store.close()


def send(world, core, path, body=None, *, signed=True, client=CLIENT):
    data = b"" if body is None else json.dumps({"csv": body}).encode()
    verb = "GET" if body is None else "POST"
    headers = sign_request(world.key, client, verb, path, data, world.clock(), version="1.1")
    if not signed:
        headers = {"X-Atlas-API-Version": "1.1"}
    response = core.api.handle(Request(verb, path, headers, data))
    return response.status, json.loads(response.body)


def test_import_requires_signed_owner_and_independent_health_grant(health):
    world, core, source, _, _ = health
    assert send(world, core, PATH, HEADER + FIRST, signed=False)[0] == 401
    world.enable(core, "finance")
    assert send(world, core, PATH, HEADER + FIRST)[0] == 403
    world.clients.register("paired-phone", world.key.public_key(), owner=False)
    world.enable(core, "health")
    assert send(world, core, PATH, HEADER + FIRST, client="paired-phone")[0] == 403
    assert source.records == {}


def test_import_is_durable_deduplicated_and_visible_in_the_gated_summary(health):
    world, core, source, store_path, store_key = health
    world.enable(core, "health")
    assert send(world, core, PATH, "\ufeff" + HEADER + FIRST + SECOND + FIRST) == (200, {"imported": 2, "duplicates": 1})
    reopened = RecordStore(store_path, store_key, frozenset({"health"}))
    try:
        assert len(reopened.in_domain("health")) == 2
        assert {record.fields["value"] for record in source.records.values()} == {"63.125", "63.75"}
    finally:
        reopened.close()
    assert send(world, core, PATH, HEADER + SECOND + FIRST) == (200, {"imported": 0, "duplicates": 2})
    assert send(world, core, PATH, HEADER + FIRST.replace("08:00:00+00:00", "10:00:00+02:00")) == (200, {"imported": 0, "duplicates": 1})
    status, summary = send(world, core, "/v1/health/summary")
    assert status == 200 and summary["state"] == "ready"
    assert "63.75" in repr(summary)
    assert b"Weight, morning" not in store_path.read_bytes()
    core.designation.withdraw("health", "withdraw-imported-health")
    assert send(world, core, "/v1/health/summary")[1]["state"] == "denied"


@pytest.mark.parametrize(
    "bad",
    [
        FIRST.replace("+00:00", ""),
        FIRST.replace("63.125", "NaN"),
        FIRST.replace("2026", "2099"),
        FIRST.replace("measured", "unknown"),
        FIRST.rstrip() + ",extra\n",
        FIRST * 250,
        '"unclosed\n',
    ],
)
def test_invalid_row_leaves_no_rows_or_history(health, bad):
    world, core, source, _, _ = health
    world.enable(core, "health")
    assert send(world, core, PATH, HEADER + FIRST + bad)[0] == 400
    assert source.records == {}
    assert source._store.latest_seq() == 0


def test_withdrawal_after_staging_leaves_no_rows_or_history(health, monkeypatch):
    world, core, source, _, _ = health
    world.enable(core, "health")
    guard = core.designation.commit_if_current

    def withdraw_then_commit(domain, grant, commit):
        core.designation.withdraw("health", "withdraw-before-batch-commit")
        return guard(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", withdraw_then_commit)
    assert send(world, core, PATH, HEADER + FIRST + SECOND)[0] == 403
    assert source.records == {}
    assert source._store.latest_seq() == 0


def test_manual_reading_is_also_atomic_if_the_owner_withdraws_access_before_commit(health, monkeypatch):
    world, core, source, _, _ = health
    world.enable(core, "health")
    guard = core.designation.commit_if_current
    path = "/v1/health/readings"
    entry = {"id": "manual-weight", "observed_at": "2026-10-12T08:00:00Z", "measure": "Weight", "unit": "kg", "value": "63.125", "basis": "measured"}
    data = json.dumps(entry).encode()

    def save():
        headers = sign_request(world.key, CLIENT, "POST", path, data, world.clock(), version="1.1")
        return core.api.handle(Request("POST", path, headers, data))

    def withdraw_then_commit(domain, grant, commit):
        core.designation.withdraw("health", "withdraw-before-manual-commit")
        return guard(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", withdraw_then_commit)
    assert save().status == 403
    assert source.records == {} and source._store.latest_seq() == 0
    monkeypatch.setattr(core.designation, "commit_if_current", guard)
    world.enable(core, "health")
    assert json.loads(save().body)["status"] == "saved"
    assert json.loads(save().body)["status"] == "already_saved"
    assert source._store.latest_seq() == 1


def medication(world, core, path, body=None, *, client=CLIENT):
    data = b"" if body is None else json.dumps(body).encode()
    verb = "GET" if body is None else "POST"
    headers = sign_request(world.key, client, verb, path, data, world.clock(), version="1.1")
    reply = core.api.handle(Request(verb, path, headers, data))
    return reply.status, json.loads(reply.body)


def test_medication_notes_are_separate_from_measurements_and_do_not_return_after_removal(health):
    world, core, source, store_path, store_key = health
    path = "/v1/health/medication-log"
    entry = {"id": "test-med-note-481", "name": "PRIVATE_LABEL_702", "recorded_at": "2026-10-12T08:00:00Z", "note": "Owner-entered label"}
    assert medication(world, core, path, entry)[0] == 403
    world.clients.register("paired-phone", world.key.public_key(), owner=False)
    world.enable(core, "health")
    assert medication(world, core, path, client="paired-phone")[0] == 403
    assert medication(world, core, path, entry, client="paired-phone")[0] == 403
    assert medication(world, core, path, {**entry, "recorded_at": "2099-12-01T10:00:00Z"})[0] == 400
    assert medication(world, core, path, entry) == (200, {"id": entry["id"], "status": "saved"})
    assert medication(world, core, path, entry)[1]["status"] == "already_saved"
    assert medication(world, core, path, {**entry, "note": "not the same note"})[0] == 409
    _, loaded = medication(world, core, path)
    assert loaded["entries"] == [{**entry, "recorded_at": "2026-10-12T08:00:00+00:00"}]
    assert source.records == {} and send(world, core, "/v1/health/summary")[1]["state"] == "empty"
    reopened = RecordStore(store_path, store_key, frozenset({"health"}))
    try:
        assert StoredRecords(reopened, "health").owner_medication_log() == loaded
    finally:
        reopened.close()
    assert entry["name"].encode() not in store_path.read_bytes()
    assert medication(world, core, path + "/remove", {"id": entry["id"]})[1]["status"] == "removed"
    assert medication(world, core, path + "/remove", {"id": entry["id"]})[1]["status"] == "already_removed"
    assert medication(world, core, path, entry)[0] == 409
    assert medication(world, core, path)[1] == {"entries": [], "has_earlier": False}


def test_medication_write_is_rolled_back_when_health_access_changes_during_commit(health, monkeypatch):
    world, core, _, _, _ = health
    path = "/v1/health/medication-log"
    world.enable(core, "health")
    guard = core.designation.commit_if_current

    def withdraw_then_commit(domain, grant, commit):
        core.designation.withdraw("health", "withdraw-before-medication-commit")
        return guard(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", withdraw_then_commit)
    entry = {"id": "test-med-note", "name": "Sample only", "recorded_at": "2026-10-12T08:00:00Z", "note": ""}
    assert medication(world, core, path, entry)[0] == 403
    assert medication(world, core, path)[0] == 403
    world.enable(core, "health")
    assert medication(world, core, path)[1]["entries"] == []


def test_older_medication_notes_are_available_by_cursor_without_overlap(health):
    world, core, _, _, _ = health
    path = "/v1/health/medication-log"
    world.enable(core, "health")
    records = [
        {
            "id": f"med-item-{i:02}",
            "name": "Sample",
            "recorded_at": "2026-10-12T08:00:00Z",
            "note": "",
        }
        for i in range(52)
    ]
    for record in records:
        assert medication(world, core, path, record)[0] == 200
    status, page = medication(world, core, path)
    assert status == 200 and page["has_earlier"] is True and len(page["entries"]) == 50
    assert page["entries"][0]["id"] == "med-item-51"
    cursor = page["entries"][-1]["id"]
    assert cursor == "med-item-02"
    status, older = medication(world, core, path + "?before=" + cursor)
    assert status == 200 and older["has_earlier"] is False
    assert [row["id"] for row in older["entries"]] == ["med-item-01", "med-item-00"]
    assert medication(world, core, path + "?before=&other=unsupported")[0] == 400
    assert medication(world, core, path + "/remove", {"id": cursor})[0] == 200
    assert medication(world, core, path + "?before=" + cursor)[0] == 404
    core.designation.withdraw("health", "withdraw-between-pages")
    assert medication(world, core, path + "?before=med-item-01")[0] == 403


def test_wellness_plan_is_private_encrypted_revisable_and_not_a_reading(health):
    world, core, source, data_path, key = health
    path = "/v1/health/wellness-plan"
    empty = {"revision": 0, "meals": "", "fitness": ""}
    draft = {**empty, "meals": "  PRIVATE_MEAL_PLAN_030124  ", "fitness": "Owner's walking plan"}
    assert medication(world, core, path, draft)[0] == 403
    world.enable(core, "health")
    world.clients.register("paired-phone", world.key.public_key(), owner=False)
    assert medication(world, core, path, client="paired-phone")[0] == 403
    assert medication(world, core, path, draft, client="paired-phone")[0] == 403
    assert medication(world, core, path) == (200, empty)
    assert medication(world, core, path, {**draft, "meals": "x" * 4001})[0] == 400
    assert medication(world, core, path, {**draft, "meals": "界" * 3000})[0] == 400
    assert medication(world, core, path, {**draft, "meals": "a\x00b"})[0] == 400
    saved = {"revision": 1, "meals": draft["meals"].strip(), "fitness": draft["fitness"]}
    assert medication(world, core, path, draft) == (200, saved)
    assert medication(world, core, path, {**draft, "fitness": "stale update"})[0] == 409
    assert source.records == {} and send(world, core, "/v1/health/summary")[1]["state"] == "empty"
    reopened = RecordStore(data_path, key, frozenset({"health"}))
    try:
        assert StoredRecords(reopened, "health").owner_wellness_plan(None, lambda _: False) == saved
    finally:
        reopened.close()
    assert saved["meals"].encode() not in data_path.read_bytes()
    assert medication(world, core, path, {**empty, "revision": 1}) == (200, {**empty, "revision": 2})
    assert medication(world, core, path, draft)[0] == 409


def test_wellness_plan_withdrawal_rolls_back_save(health, monkeypatch):
    world, core, _, _, _ = health
    path = "/v1/health/wellness-plan"
    world.enable(core, "health")
    guard = core.designation.commit_if_current

    def withdraw_then_commit(domain, grant, commit):
        core.designation.withdraw("health", "withdraw-before-plan-commit")
        return guard(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", withdraw_then_commit)
    assert medication(world, core, path, {"revision": 0, "meals": "Example", "fitness": ""})[0] == 403
    assert medication(world, core, path)[0] == 403
    world.enable(core, "health")
    assert medication(world, core, path)[1] == {"revision": 0, "meals": "", "fitness": ""}


@pytest.mark.parametrize("lease", ["replace_grant", "revoke_owner"])
@pytest.mark.parametrize("resource", ["medication-log", "wellness-plan"])
def test_private_health_text_is_withheld_after_authority_changes_during_serialization(health, monkeypatch, lease, resource):
    world, core, _, _, _ = health
    world.enable(core, "health")
    path = "/v1/health/" + resource
    if resource == "medication-log":
        payload = {"id": "test-private-note", "name": "Private text", "recorded_at": "2026-10-12T08:00:00Z", "note": ""}
        target = "OwnerMedicationLog"
    else:
        payload = {"revision": 0, "meals": "Private text", "fitness": ""}
        target = "OwnerWellnessPlan"
    assert medication(world, core, path, payload)[0] == 200
    reply = core.api._reply

    def during_reply(status, value, contract, version="1.0"):
        result = reply(status, value, contract, version)
        if contract == target:
            if lease == "replace_grant":
                core.designation.withdraw("health", "withdraw-final-health-reply")
                world.enable(core, "health")
            else:
                world.clients.revoke("client-mac-0001")
        return result

    monkeypatch.setattr(core.api, "_reply", during_reply)
    status, result = medication(world, core, path)
    assert status == 403
    assert result["code"] == ("source_denied" if lease == "replace_grant" else "forbidden")
    assert "Private text" not in repr(result)


def test_lost_owner_cannot_commit_a_private_health_note(health, monkeypatch):
    world, core, source, _, _ = health
    world.enable(core, "health")
    guard = core.designation.commit_if_current

    def revoke_owner_then_commit(domain, grant, commit):
        world.clients.revoke("client-mac-0001")
        return guard(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", revoke_owner_then_commit)
    entry = {"id": "test-denied-note", "name": "Synthetic", "recorded_at": "2026-10-12T08:00:00Z", "note": ""}
    status, result = medication(world, core, "/v1/health/medication-log", entry)
    assert status == 403 and result["code"] == "forbidden"
    assert source.owner_medication_log()["entries"] == []


def test_health_summary_orders_timestamped_readings_by_actual_instant_and_applies_utc_periods(tmp_path):
    from atlas_core.records import InMemoryRecords, Record

    fields = {"measure": "fixture measurement", "unit": "bpm", "source": "synthetic"}
    records = [
        Record("near-local-midnight", "health", "2026-10-14T01:15:00+05:30", "Fixture reading", fields | {"value": "40"}),
        Record("smaller-clock-later", "health", "2026-10-13T23:45:00-03:00", "Fixture reading", fields | {"value": "60"}),
        Record("date-no-time", "health", "2026-10-14", "Fixture reading", fields | {"value": "50"}),
    ]
    world = DomainWorld(tmp_path)
    world.os.set("health", "granted")
    world.clock.now = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
    world.sources["health"] = InMemoryRecords("health", records)
    try:
        core = world.build()
        world.enable(core, "health")
        code, result = send(world, core, "/v1/health/summary?days=7")
        assert code == 200 and result["reading_count"] == 2
        assert result["period"] == {"from": "2026-10-14", "through": "2026-10-20"}
        [measure] = result["measures"]
        assert measure["latest"]["date"] == "2026-10-14" and measure["latest"]["value"] == "60"
        assert measure["minimum"] == "50" and measure["average"] == "55.00"
    finally:
        world.close()
