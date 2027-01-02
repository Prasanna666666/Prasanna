"""GDPR Art. 15 and 20: the owner's subject export. One request writes one sealed file (AES-256-GCM, owner-only) holding every Health and Finance
record, with one content-free access-log line for the whole export. The route is owner-only, a read that cannot be logged writes nothing, and
the reply carries only the file name and the counts."""

from __future__ import annotations

import hashlib
import hmac
import json
import stat

import pytest
from conftest import KEY
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from test_domains import HEALTH, DomainWorld
from test_finance_entry import ENTRY, PATH
from test_restricted_erasure import OTHER, OWNER, send

from atlas_core.api import Request
from atlas_core.finance_calc import MONEY_DOMAIN
from atlas_core.health_calc import HEALTH_DOMAIN
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

EXPORT = "/v1/records/export"
MAGIC = b"ATLSUB1\n"


@pytest.fixture
def restricted(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register(OTHER, world.key.public_key(), owner=False)
    finance = RecordStore(tmp_path / "finance.sqlite", KEY + "manual-finance", frozenset({"finance"}))
    health = RecordStore(tmp_path / "health.sqlite", KEY + "health-store", frozenset({"health"}))
    world.sources["finance"] = StoredRecords(finance, "finance")
    world.sources["health"] = StoredRecords(health, "health")
    core = world.build(edits_key=KEY + "edits")
    world.enable(core, "finance")
    world.enable(core, "health")
    try:
        yield world, core, finance, health
    finally:
        world.close()
        finance.close()
        health.close()


def export_dir(world):
    return world.tmp / "core" / "exports"


def open_export(world, name: str) -> dict:
    """Decrypt one export with the key the Core derives from its designation key. Only the owner's Core can do this."""
    key = hmac.new((KEY + "d").encode(), b"atlas subject export v1", hashlib.sha256).digest()
    blob = (export_dir(world) / name).read_bytes()
    assert blob[: len(MAGIC)] == MAGIC
    nonce, sealed = blob[len(MAGIC) : len(MAGIC) + 12], blob[len(MAGIC) + 12 :]
    return json.loads(AESGCM(key).decrypt(nonce, sealed, name.encode("ascii")))


def audit_lines(world) -> list[str]:
    path = world.tmp / "core" / "read-audit.jsonl"
    return path.read_text().splitlines() if path.exists() else []


def test_the_owner_export_writes_one_sealed_file_with_every_health_and_finance_record(restricted):
    world, core, _, health = restricted
    assert send(world, core, "POST", PATH, ENTRY)[0] == 201
    health.create(HEALTH[0])
    assert MONEY_DOMAIN == "finance" and HEALTH_DOMAIN == "health"  # the reply's keys name the domains

    status, body = send(world, core, "POST", EXPORT, {})

    assert status == 200, body
    assert set(body) == {"status", "file", "records"} and body["status"] == "written"
    assert body["records"] == {"health": 1, "finance": 1}
    name = body["file"]
    assert name.startswith("subject-export-") and name.endswith(".sealed") and "/" not in name
    path = export_dir(world) / name
    assert path.is_file() and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(export_dir(world).stat().st_mode) == 0o700
    raw = path.read_bytes()
    assert b"PRIVATE_LABEL_475" not in raw and HEALTH[0].title.encode() not in raw  # nothing readable without the key
    opened = open_export(world, name)
    assert {r["record_id"] for r in opened["records"][MONEY_DOMAIN]} == {ENTRY["id"]}
    assert {r["record_id"] for r in opened["records"][HEALTH_DOMAIN]} == {HEALTH[0].record_id}
    assert opened["records"][HEALTH_DOMAIN][0]["title"] == HEALTH[0].title and opened["exported_at"]


def test_the_export_writes_exactly_one_content_free_access_line_for_the_whole_read(restricted):
    world, core, _, health = restricted
    send(world, core, "POST", PATH, ENTRY)
    health.create(HEALTH[0])
    before = audit_lines(world)

    status, _ = send(world, core, "POST", EXPORT, {})

    assert status == 200
    new = audit_lines(world)[len(before) :]
    assert len(new) == 1
    entry = json.loads(new[0])
    assert entry["domain"] == "records" and entry["route"] == "OwnerRecordExport" and entry["count"] == 2
    assert "PRIVATE_LABEL_475" not in new[0] and HEALTH[0].title not in new[0] and "500.25" not in new[0]


def test_each_export_is_a_new_file_and_nothing_existing_is_overwritten(restricted):
    world, core, _, _ = restricted
    names = {send(world, core, "POST", EXPORT, {})[1]["file"] for _ in range(2)}
    assert len(names) == 2 and all((export_dir(world) / n).is_file() for n in names)


def test_a_non_owner_gets_not_found_and_nothing_is_written(restricted):
    world, core, _, _ = restricted
    before = audit_lines(world)

    status, body = send(world, core, "POST", EXPORT, {}, client=OTHER)

    assert status == 404 and body["code"] == "not_found"
    assert not export_dir(world).exists() and audit_lines(world) == before


def test_only_a_post_with_an_empty_object_is_accepted(restricted):
    world, core, _, _ = restricted
    assert send(world, core, "GET", EXPORT)[0] == 400
    assert send(world, core, "POST", EXPORT, {"path": "/tmp/x"})[0] == 400  # no field is accepted: the export has no options
    assert not export_dir(world).exists()


def test_a_read_that_cannot_be_logged_writes_no_export(restricted):
    world, core, _, _ = restricted
    (world.tmp / "core").mkdir(exist_ok=True)
    (world.tmp / "core" / "read-audit.jsonl").write_text("this is not a verified log\n")

    status, _ = send(world, core, "POST", EXPORT, {})

    assert status == 500
    assert not export_dir(world).exists() or not any(export_dir(world).iterdir())


def test_the_route_is_registered_in_api_1_1_only(restricted):
    world, core, _, _ = restricted
    data = b"{}"
    headers = sign_request(world.key, OWNER, "POST", EXPORT, data, world.clock(), version="1.0")
    reply = core.api.handle(Request("POST", EXPORT, headers, data))
    assert reply.status == 404
