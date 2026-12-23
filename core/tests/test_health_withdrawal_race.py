"""A Health reply prepared while the Health grant is active must not be delivered after the grant is withdrawn (P1 Health withdrawal race).

The signed owner GET for the medication log is serialized while the grant is current; the grant is then withdrawn before
Response.for_delivery() (the transport's last check). The delivered bytes must not contain the synthetic medication note.
Synthetic data only; no real owner data and no Mac.
"""

import json

from conftest import KEY
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

CLIENT = "client-mac-0001"
PATH = "/v1/health/medication-log"
NOTE = "SYNTHETIC_MEDICATION_NOTE_314"
ENTRY = {"id": "test-med-race-1", "name": "Synthetic label", "recorded_at": "2026-10-12T08:00:00Z", "note": NOTE}


def _signed(world, verb, path, body=None):
    data = b"" if body is None else json.dumps(body).encode()
    headers = sign_request(world.key, CLIENT, verb, path, data, world.clock(), version="1.1")
    return Request(verb, path, headers, data)


def _core(tmp_path):
    world = DomainWorld(tmp_path)
    store = RecordStore(tmp_path / "health.sqlite", KEY + "race", frozenset({"health"}))
    world.sources["health"] = StoredRecords(store, "health")
    core = world.build()
    return world, core, store


def test_a_medication_reply_whose_health_grant_is_withdrawn_before_delivery_sends_no_note(tmp_path):
    world, core, store = _core(tmp_path)
    try:
        world.enable(core, "health")
        saved = core.api.handle(_signed(world, "POST", PATH, ENTRY))
        assert saved.status == 200
        reply = core.api.handle(_signed(world, "GET", PATH))
        assert reply.status == 200 and NOTE.encode() in reply.body  # positive control: the note is prepared while granted
        core.designation.withdraw("health", "withdraw-between-serialization-and-delivery")
        sent = reply.for_delivery()
        assert NOTE.encode() not in sent.body  # the prepared bytes are not sent after withdrawal
        assert sent.status != 200
    finally:
        world.close()
        store.close()


def test_a_medication_reply_is_delivered_when_the_grant_stays_active(tmp_path):
    world, core, store = _core(tmp_path)
    try:
        world.enable(core, "health")
        assert core.api.handle(_signed(world, "POST", PATH, ENTRY)).status == 200
        reply = core.api.handle(_signed(world, "GET", PATH))
        sent = reply.for_delivery()
        assert sent.status == 200 and NOTE.encode() in sent.body and sent.body == reply.body
    finally:
        world.close()
        store.close()
