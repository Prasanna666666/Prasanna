"""GDPR Art. 17 and Art. 30 for the Finance and Health stores: an owner erasure leaves no content behind (records, history, derived index), a second
erase is refused cleanly, the route is owner-only, and every Finance or Health read writes exactly one content-free line to the access log."""

from __future__ import annotations

import json
import stat

import pytest
from conftest import KEY
from test_domains import HEALTH, DomainWorld
from test_finance_entry import ENTRY, PATH

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.read_audit import ReadAuditError, ReadAuditFile, count_of
from atlas_core.recordstore import RecordStore, StoredRecords

FINANCE_ERASE = "/v1/finance/entry/erase"
HEALTH_ERASE = "/v1/health/readings/erase"
OWNER, OTHER = "client-mac-0001", "phone-device-0001"


@pytest.fixture
def restricted(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register(OTHER, world.key.public_key(), owner=False)
    finance = RecordStore(tmp_path / "finance.sqlite", KEY + "manual-finance", frozenset({"finance"}))
    health = RecordStore(tmp_path / "health.sqlite", KEY + "health-store", frozenset({"health"}))
    world.sources["finance"] = StoredRecords(finance, "finance")
    world.sources["health"] = StoredRecords(health, "health")
    core = world.build(edits_key=KEY + "edits")  # the Action Gateway (and so the approval-gated erase actions) exists only with the edits store
    world.enable(core, "finance")  # the owner's Finance and Health grants, as the app's first-run consent gives them
    world.enable(core, "health")
    try:
        yield world, core, finance, health
    finally:
        world.close()
        finance.close()
        health.close()


def send(world, core, verb, path, body=None, *, client=OWNER, version="1.1"):
    data = b"" if body is None else json.dumps(body).encode()
    headers = sign_request(world.key, client, verb, path, data, world.clock(), version=version)
    reply = core.api.handle(Request(verb, path, headers, data))
    return reply.status, json.loads(reply.body)


def erase(world, core, path, record_id):
    """The owner's flow for an erasure: the held answer, the approval of this exact id, then the approved erasure."""
    status, held = send(world, core, "POST", path, {"id": record_id})
    assert status == 200 and held["status"] == "needs_approval", held
    send(world, core, "POST", "/v1/actions/approve", {"approval_id": held["approval_id"]})
    return send(world, core, "POST", path, {"id": record_id, "approval_id": held["approval_id"]})


def mentions(store: RecordStore, text: str) -> bool:
    """Does any table of the store, history and receipts included, still hold this text?"""
    conn = store._conn
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in conn.execute(f'SELECT * FROM "{table}"').fetchall():  # nosec B608 - table names come from sqlite_master
            if any(isinstance(value, str) and text in value for value in tuple(row)):
                return True
    return False


def audit_lines(world) -> list[str]:
    path = world.tmp / "core" / "read-audit.jsonl"
    return path.read_text().splitlines() if path.exists() else []


# ---- erasure -----------------------------------------------------------------------------------------------------------------------------------------------


def test_finance_erase_leaves_no_value_in_records_history_or_receipts_and_a_receipt_stays(restricted):
    world, core, finance, _ = restricted
    assert send(world, core, "POST", PATH, ENTRY)[0] == 201
    assert mentions(finance, "PRIVATE_LABEL_475")  # the value is there before the erasure
    assert finance.history(ENTRY["id"])  # and in the history

    status, body = erase(world, core, FINANCE_ERASE, ENTRY["id"])

    assert status == 200 and body == {"id": ENTRY["id"], "status": "erased"}
    assert not mentions(finance, "PRIVATE_LABEL_475") and not mentions(finance, "500.25")
    assert finance.history(ENTRY["id"]) == []
    assert finance._conn.execute("SELECT domain FROM erased_records WHERE record_id=?", (ENTRY["id"],)).fetchone()[0] == "finance"


def test_a_second_erase_is_refused_cleanly_and_changes_nothing(restricted):
    world, core, finance, _ = restricted
    send(world, core, "POST", PATH, ENTRY)
    assert erase(world, core, FINANCE_ERASE, ENTRY["id"])[0] == 200

    status, body = erase(world, core, FINANCE_ERASE, ENTRY["id"])

    assert status == 409 and body["code"] == "conflict"
    assert finance._conn.execute("SELECT COUNT(*) FROM erased_records").fetchone()[0] == 1
    assert not mentions(finance, "PRIVATE_LABEL_475")


def test_an_unknown_finance_id_is_refused_without_a_receipt(restricted):
    world, core, finance, _ = restricted
    status, body = erase(world, core, FINANCE_ERASE, "manual-fin-00000000-0000-0000-0000-000000000000")
    assert status == 409 and body["code"] == "conflict"  # refused by the handler; the gateway reports the refusal as handler_failed
    assert finance._conn.execute("SELECT COUNT(*) FROM erased_records").fetchone()[0] == 0


def test_erasing_a_health_reading_removes_it_the_same_way(restricted):
    world, core, _, health = restricted
    reading = HEALTH[0]
    health.create(reading)
    assert mentions(health, reading.title)

    status, body = erase(world, core, HEALTH_ERASE, reading.record_id)

    assert status == 200 and body == {"id": reading.record_id, "status": "erased"}
    assert not mentions(health, reading.title)
    assert health.history(reading.record_id) == []
    status, body = erase(world, core, HEALTH_ERASE, reading.record_id)
    assert status == 409 and body["code"] == "conflict"


def test_the_erase_routes_are_owner_only_and_answer_not_found_to_anyone_else(restricted):
    world, core, finance, _ = restricted
    send(world, core, "POST", PATH, ENTRY)
    status, body = send(world, core, "POST", FINANCE_ERASE, {"id": ENTRY["id"]}, client=OTHER)
    assert status == 404 and body["code"] == "not_found"
    status, body = send(world, core, "POST", HEALTH_ERASE, {"id": HEALTH[0].record_id}, client=OTHER)
    assert status == 404 and body["code"] == "not_found"
    assert finance.get(ENTRY["id"]).record.fields["merchant"] == ENTRY["description"]  # nothing was erased


def test_erasing_clears_the_derived_index_that_answers_from_the_store(restricted):
    world, core, _, _ = restricted
    send(world, core, "POST", PATH, ENTRY)
    index = core.indexes["finance"]
    index.scan()
    index.run(max_messages=50)
    assert mentions(index, "PRIVATE_LABEL_475")  # the index holds the text before the erasure

    assert erase(world, core, FINANCE_ERASE, ENTRY["id"])[0] == 200

    assert not mentions(index, "PRIVATE_LABEL_475")


# ---- the access log ----------------------------------------------------------------------------------------------------------------------------------------


def test_one_finance_read_writes_exactly_one_content_free_line(restricted):
    world, core, _, _ = restricted
    send(world, core, "POST", PATH, ENTRY)
    before = audit_lines(world)

    status, _ = send(world, core, "GET", "/v1/finance/summary")

    assert status == 200
    after = audit_lines(world)
    assert len(after) == len(before) + 1
    line = json.loads(after[-1])
    assert set(line) == {"seq", "at", "domain", "route", "count", "prev", "digest"}
    assert line["domain"] == "finance" and line["route"] == "FinanceSummary" and isinstance(line["count"], int)
    for value in ("PRIVATE_LABEL_475", "500.25", ENTRY["category"], ENTRY["date"]):
        assert value not in after[-1]


def test_one_health_read_writes_exactly_one_line_and_a_denied_stranger_writes_none(restricted):
    world, core, _, health = restricted
    health.create(HEALTH[0])
    before = audit_lines(world)

    status, _ = send(world, core, "GET", "/v1/health/summary")
    assert status == 200
    after = audit_lines(world)
    assert len(after) == len(before) + 1 and json.loads(after[-1])["domain"] == "health"
    assert HEALTH[0].title not in after[-1]

    send(world, core, "GET", "/v1/health/summary", client=OTHER)
    assert audit_lines(world) == after


def test_the_access_log_is_owner_only_and_verifies(restricted):
    world, core, _, _ = restricted
    send(world, core, "GET", "/v1/finance/summary")
    path = world.tmp / "core" / "read-audit.jsonl"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert ReadAuditFile(path).entries() is not None


# ---- the log itself ----------------------------------------------------------------------------------------------------------------------------------------


def test_the_log_chains_its_lines_and_refuses_to_continue_a_damaged_chain(tmp_path):
    log = ReadAuditFile(tmp_path / "read-audit.jsonl")
    for route in ("FinanceSummary", "HealthSummary", "HealthHistoryPage"):
        log.record("health" if route.startswith("Health") else "finance", route, 3)
    entries = log.entries()
    assert [e["seq"] for e in entries] == [1, 2, 3] and entries[1]["prev"] == entries[0]["digest"]

    lines = (tmp_path / "read-audit.jsonl").read_text().splitlines()
    edited = json.loads(lines[1])
    edited["count"] = 0
    lines[1] = json.dumps(edited, sort_keys=True)
    (tmp_path / "read-audit.jsonl").write_text("\n".join(lines) + "\n")

    assert log.entries() is None
    with pytest.raises(ReadAuditError) as refused:
        log.record("finance", "FinanceSummary", 1)
    assert refused.value.code == "read_audit_unverified"


def test_a_value_that_is_not_a_domain_route_or_count_writes_nothing(tmp_path):
    log = ReadAuditFile(tmp_path / "read-audit.jsonl")
    for domain, route, count in (
        ("Finance Ledger", "FinanceSummary", 1),
        ("finance", "Summary 500.25", 1),
        ("finance", "FinanceSummary", -1),
        ("finance", "X", True),
    ):
        with pytest.raises(ReadAuditError) as refused:
            log.record(domain, route, count)
        assert refused.value.code == "read_audit_invalid"
    assert not (tmp_path / "read-audit.jsonl").exists()


def test_the_count_is_the_items_a_reply_carries():
    assert count_of({"rows": [1, 2], "state": "ready", "more": []}) == 2
    assert count_of({"record_id": "x", "text": "body"}) == 1
    assert count_of({"state": "denied"}) == 0


def test_a_domain_question_writes_one_content_free_line(tmp_path):
    """The owner's Finance question (POST /v1/domain/ask): one line with the domain, the route and the number of lines asked about, never the question or a figure."""
    from core_factory import build_config
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_client import RunScripted
    from test_domain_answer import FINANCE_LINES
    from test_domains import FINANCE

    from atlas_core.api import Request
    from atlas_core.app import Core
    from atlas_core.identity import ClientRegistry
    from atlas_core.identity import sign_request as sign
    from atlas_core.models import ModelStore
    from atlas_core.records import InMemoryRecords

    owner = Ed25519PrivateKey.generate()
    registry = ClientRegistry()
    registry.register("desktop-owner", owner.public_key(), owner=True)
    c = build_config(tmp_path / "atlas", tmp_path / "private.sock", None)
    c.clients = registry
    c.records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), "f" * 40)}
    c.os_permissions.set("finance", "granted")
    c.runtime = RunScripted({"rent": {"mode": "honest_all", "lang": "en", "answer": "The rent was 900.00 EUR.", "quotes": ["900.00"]}})
    c.runtime.current = "rent"
    weights = c.data_dir / "models" / "primary-1"
    weights.mkdir(parents=True)
    (weights / "w.safetensors").write_bytes(b"w")
    ModelStore(weights.parent, c.manifest, c.model_record_key).import_model("primary-1")
    core = Core(c)

    def call(method, route, payload):
        data = json.dumps(payload).encode()
        headers = sign(owner, "desktop-owner", method, route, data, c.clock(), version="1.1")
        return core.api.handle(Request(method, route, headers, data))

    log = c.data_dir / "read-audit.jsonl"
    try:
        assert call("POST", "/v1/consent", {"sources": ["finance"]}).status == 201
        before = log.read_text().splitlines() if log.exists() else []
        response = call("POST", "/v1/domain/ask", {"domain": "finance", "question": "What was the rent?", "lines": FINANCE_LINES})
        assert response.status == 200, response.body
        after = log.read_text().splitlines()
        assert len(after) == len(before) + 1
        line = json.loads(after[-1])
        assert (line["domain"], line["route"], line["count"]) == ("finance", "RestrictedDomainQuestion", len(FINANCE_LINES))
        assert "What was the rent?" not in after[-1] and "900.00" not in after[-1] and "Synthetic" not in after[-1]
    finally:
        assert core.close()


def test_a_read_is_not_served_when_the_access_log_cannot_be_verified(restricted):
    """Fail closed: a damaged access log stops Finance and Health reads, so nothing is served that is not logged."""
    world, core, _, _ = restricted
    send(world, core, "POST", PATH, ENTRY)
    assert send(world, core, "GET", "/v1/finance/summary")[0] == 200
    (world.tmp / "core" / "read-audit.jsonl").write_text("not a log line\n")

    status, body = send(world, core, "GET", "/v1/finance/summary")

    assert status >= 400 and "PRIVATE_LABEL_475" not in json.dumps(body) and "500.25" not in json.dumps(body)
