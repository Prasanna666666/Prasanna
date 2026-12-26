"""HLT-03 Core side: a signed owner Apple client sends a batch of HealthKit samples. Synthetic data only.

The Core stores a batch atomically under the owner's Health grant, de-duplicates a resent sample by its HealthKit sample id, refuses a bad
batch without naming any value, and keeps no HealthKit sample content in clear on disk. Reading goes through the same gated summary as every
other Health record. The signed native client itself is not in this repository (Blocked on a Mac; see HLT-03)."""

import json
import logging

import pytest
from conftest import KEY
from test_domains import DomainWorld

from atlas_core import contracts
from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

CLIENT = "client-mac-0001"
PATH = "/v1/health/import/healthkit"
SAMPLE_A = "3F2A7C10-1B2D-4E5F-8A9B-0C1D2E3F4A5B"
SAMPLE_B = "9E8D7C6B-5A49-4837-9261-A0B1C2D3E4F5"
FIRST = {"id": SAMPLE_A, "observed_at": "2026-10-12T08:00:00+00:00", "measure": "heart_rate", "unit": "bpm", "value": "61", "basis": "measured"}
SECOND = {"id": SAMPLE_B, "observed_at": "2026-10-13T10:00:00+02:00", "measure": "heart_rate", "unit": "bpm", "value": "64.5", "basis": "measured"}


@pytest.fixture
def health(tmp_path):
    world = DomainWorld(tmp_path)
    store_path, store_key = tmp_path / "health.sqlite", KEY + "healthkit"
    store = RecordStore(store_path, store_key, frozenset({"health"}))
    source = StoredRecords(store, "health")
    world.sources["health"] = source
    core = world.build()
    try:
        yield world, core, source, store_path, store_key
    finally:
        world.close()
        store.close()


def send(world, core, body=None, *, signed=True, client=CLIENT, raw=None):
    data = raw if raw is not None else json.dumps({"samples": body}).encode()
    headers = sign_request(world.key, client, "POST", PATH, data, world.clock(), version="1.1")
    if not signed:
        headers = {"X-Atlas-API-Version": "1.1"}
    response = core.api.handle(Request("POST", PATH, headers, data))
    return response.status, response.body.decode()


def test_contract_names_the_batch_and_refuses_extra_fields():
    ok = {"samples": [FIRST]}
    assert contracts.validate("OwnerHealthKitSamples", ok, "1.1") is None
    with pytest.raises(contracts.ContractError):
        contracts.validate("OwnerHealthKitSamples", {"samples": [{**FIRST, "source_bundle": "com.example.app"}]}, "1.1")
    with pytest.raises(contracts.ContractError):
        contracts.validate("OwnerHealthKitSamples", {"samples": [FIRST] * 251}, "1.1")
    with pytest.raises(contracts.ContractError):
        contracts.validate("OwnerHealthKitSamples", {"samples": []}, "1.1")
    assert contracts.validate("OwnerHealthKitReceipt", {"imported": 2, "duplicates": 0}, "1.1") is None


def test_import_requires_signed_owner_and_the_health_grant(health):
    world, core, source, _, _ = health
    assert send(world, core, [FIRST], signed=False)[0] == 401
    world.enable(core, "finance")
    assert send(world, core, [FIRST])[0] == 403
    world.clients.register("paired-phone", world.key.public_key(), owner=False)
    world.enable(core, "health")
    assert send(world, core, [FIRST], client="paired-phone")[0] == 403
    assert source.records == {}


def test_batch_is_stored_as_one_deduplicated_health_import(health):
    world, core, source, store_path, store_key = health
    world.enable(core, "health")
    assert json.loads(send(world, core, [FIRST, SECOND])[1]) == {"imported": 2, "duplicates": 0}
    assert json.loads(send(world, core, [FIRST, SECOND])[1]) == {"imported": 0, "duplicates": 2}
    assert send(world, core, [SECOND, {**SECOND, "value": "70"}])[0] == 409  # one sample id, two different values: refused, nothing stored
    assert len(source.records) == 2
    assert {record.fields["value"] for record in source.records.values()} == {"61", "64.5"}
    assert all(record.fields["source"] == "HealthKit" for record in source.records.values())
    reopened = RecordStore(store_path, store_key, frozenset({"health"}))
    try:
        assert len(reopened.in_domain("health")) == 2
    finally:
        reopened.close()


def summary(world, core):
    headers = sign_request(world.key, CLIENT, "GET", "/v1/health/summary", b"", world.clock(), version="1.1")
    response = core.api.handle(Request("GET", "/v1/health/summary", headers, b""))
    return response.status, json.loads(response.body)


def test_stored_samples_show_only_through_the_gated_summary(health):
    world, core, _, store_path, _ = health
    world.enable(core, "health")
    assert send(world, core, [FIRST, SECOND])[0] == 200
    status, body = summary(world, core)
    assert status == 200 and body["state"] == "ready"
    assert "64.5" in repr(body)
    assert b"heart_rate" not in store_path.read_bytes()
    core.designation.withdraw("health", "withdraw-healthkit-import")
    assert summary(world, core)[1]["state"] == "denied"


@pytest.mark.parametrize(
    "bad, leaked",
    [
        ({**FIRST, "value": "NaN"}, "NaN"),
        ({**FIRST, "value": "61.1234567"}, "61.1234567"),
        ({**FIRST, "observed_at": "2026-10-12T08:00:00"}, "2026-10-12T08:00:00"),
        ({**FIRST, "observed_at": "2099-01-01T00:00:00+00:00"}, "2099-01-01"),
        ({**FIRST, "basis": "inferred"}, "inferred"),
        ({**FIRST, "id": "bad id!"}, "bad id!"),
        ({**FIRST, "unit": ""}, 'bpm"'),
        ({k: v for k, v in FIRST.items() if k != "unit"}, "unit"),
        ({**FIRST, "source_bundle": "com.example.app"}, "com.example.app"),
    ],
)
def test_a_bad_sample_leaves_no_rows_history_or_value_in_the_reply(health, bad, leaked):
    world, core, source, _, _ = health
    world.enable(core, "health")
    status, body = send(world, core, [FIRST, bad])
    assert status == 400
    assert source.records == {} and source._store.latest_seq() == 0
    assert leaked not in body


@pytest.mark.parametrize("payload", [[], "not-a-list", [FIRST] * 251, [FIRST, "text"]])
def test_an_empty_oversized_or_mistyped_batch_is_refused(health, payload):
    world, core, source, _, _ = health
    world.enable(core, "health")
    assert send(world, core, payload)[0] == 400
    assert source.records == {} and source._store.latest_seq() == 0


def test_a_batch_is_atomic_if_the_owner_withdraws_access_before_commit(health, monkeypatch):
    world, core, source, _, _ = health
    world.enable(core, "health")
    guard = core.designation.commit_if_current

    def withdraw_then_commit(domain, grant, commit):
        core.designation.withdraw("health", "withdraw-before-healthkit-commit")
        return guard(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", withdraw_then_commit)
    assert send(world, core, [FIRST, SECOND])[0] == 403
    assert source.records == {} and source._store.latest_seq() == 0


def test_logs_never_carry_sample_values(health, caplog):
    world, core, _, _, _ = health
    world.enable(core, "health")
    with caplog.at_level(logging.DEBUG):
        send(world, core, [FIRST, {**SECOND, "value": "NaN"}])
    text = "\n".join(caplog.messages) + "".join(record.getMessage() for record in caplog.records)
    assert "64.5" not in text and "heart_rate" not in text
