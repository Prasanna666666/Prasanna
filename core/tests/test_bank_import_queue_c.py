"""FIN-03 (reviewer queue C): the owner imports a bank statement through the signed API. Synthetic data only; no account number is echoed."""

import base64
import json

import pytest
from conftest import KEY
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

PATH = "/v1/finance/bank-statement"
ACCOUNT = "SYNTHETIC-ACCOUNT-7731"
CSV = "Date,Description,Amount\n2026-11-01,SYNTHETIC GROCER,-42.10\n2026-11-02,SYNTHETIC EMPLOYER PAY,2500.00\n2026-11-03,BAD AMOUNT,abc\n"


def b64(text):
    return base64.b64encode(text.encode()).decode()


BODY = {"format": "csv", "content_base64": b64(CSV), "account": ACCOUNT, "currency": "EUR"}


@pytest.fixture
def finance(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register("phone-device-0001", world.key.public_key(), owner=False)
    store = RecordStore(tmp_path / "finance.sqlite", KEY + "manual-finance", frozenset({"finance"}))
    records = StoredRecords(store, "finance")
    world.sources["finance"] = records
    core = world.build()
    try:
        yield world, core, records
    finally:
        world.close()
        store.close()


def send(world, core, body, *, client="client-mac-0001"):
    data = json.dumps(body).encode()
    headers = sign_request(world.key, client, "POST", PATH, data, world.clock(), version="1.1")
    reply = core.api.handle(Request("POST", PATH, headers, data))
    return reply.status, reply.body


def test_owner_import_writes_exact_records_once_and_returns_counts_only(finance):
    world, core, records = finance
    assert send(world, core, BODY)[0] == 403  # no Finance grant yet
    world.enable(core, "finance")
    assert send(world, core, BODY, client="phone-device-0001")[0] == 403  # a paired device is not the owner
    status, raw = send(world, core, BODY)
    assert status == 201  # new rows were stored
    receipt = json.loads(raw)
    validate("OwnerBankStatementReceipt", receipt, "1.1")
    assert receipt == {
        "rows": 3,
        "added": 2,
        "already_saved": 0,
        "skipped": [{"line": 4, "code": "bad_amount"}],
    }
    assert sorted(r.fields["amount"] for r in records.records.values()) == ["2500.00", "42.10"]
    replay_status, replay = send(world, core, BODY)
    again = json.loads(replay)
    assert replay_status == 200 and (again["added"], again["already_saved"]) == (0, 2)  # a replay stores nothing
    assert len(records.records) == 2
    assert ACCOUNT.encode() not in raw and b"SYNTHETIC GROCER" not in raw


def test_the_request_is_validated_and_malformed_statements_are_refused(finance):
    world, core, records = finance
    world.enable(core, "finance")
    validate("OwnerBankStatementImport", BODY, "1.1")
    for bad in (
        {**BODY, "format": "qif"},
        {**BODY, "currency": "euro"},
        {**BODY, "content_base64": ""},
        {**BODY, "date_order": "ymd"},
        {**BODY, "extra": 1},
        {"format": "csv", "content_base64": b64(CSV), "currency": "EUR"},
        {**BODY, "content_base64": "@@@@"},
        {**BODY, "content_base64": b64("Date,Amount\n2026-01-01,1\n")},
    ):
        assert send(world, core, bad)[0] == 400, bad
    assert records.records == {}


def test_a_slash_date_needs_the_owner_to_state_the_order(finance):
    world, core, records = finance
    world.enable(core, "finance")
    slash = {**BODY, "content_base64": b64("Date,Description,Amount\n03/04/2026,SYNTHETIC SHOP,-12.00\n")}
    status, raw = send(world, core, slash)
    assert status == 200 and json.loads(raw)["skipped"] == [{"line": 2, "code": "bad_date"}]
    status, raw = send(world, core, {**slash, "date_order": "dmy"})
    assert json.loads(raw)["added"] == 1
    assert [r.date for r in records.records.values()] == ["2026-04-03"]
