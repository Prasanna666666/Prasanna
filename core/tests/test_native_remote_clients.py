"""PRD-3-02/03/04/05, portable part: what the native clients under apps/ rely on, run against a real Core and relay with synthetic data and synthetic clients.

The Swift sources are not compiled here (no Swift toolchain); these tests exercise the Core side and check that the Swift sources name only routes the contract has.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import re
import secrets
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.devices import verify_core
from atlas_core.identity import sign_request
from atlas_core.relay import Relay
from atlas_core.reply_proof import PUBLIC_KEY, SIGNATURE, WANT, canonical_reply

ROOT = Path(__file__).resolve().parents[2]
OWNER = "client-mac-0001"


class Remote:
    """A synthetic paired device doing what AtlasRemoteKit does: pair over TCP, pin the Core, sign every request and verify every reply."""

    def __init__(self, world, port: int, device_id: str) -> None:
        self.world, self.port, self.id = world, port, device_id
        self.key, self.fingerprint = Ed25519PrivateKey.generate(), ""

    def _send(self, method, target, body, headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, target, body, headers)
            reply = connection.getresponse()
            return reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()
        finally:
            connection.close()

    def pair(self, offer) -> None:
        nonce = secrets.token_hex(16)
        public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        body = json.dumps({"code": offer["code"], "device_id": self.id, "label": self.id, "public_key": public, "nonce": nonce}).encode()
        status, _, raw = self._send("POST", "/v1/devices/pair", body, {"x-atlas-api-version": "1.1"})
        assert status == 201
        value = json.loads(raw)
        core_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(value["core_public_key"]))
        assert verify_core(offer["core_fingerprint"], core_key, base64.b64decode(value["proof"]), self.key.public_key(), nonce)
        self.fingerprint = offer["core_fingerprint"]

    def call(self, method, target, value=None, *, raw: bytes | None = None):
        body = raw if raw is not None else (b"" if value is None else json.dumps(value).encode())
        headers = sign_request(self.key, self.id, method, target, body, self.world.clock(), version="1.1")
        headers[WANT] = "v1"
        status, reply, content = self._send(method, target, body, headers)
        key = base64.b64decode(reply[PUBLIC_KEY])
        assert hashlib.sha256(key).hexdigest() == self.fingerprint
        nonce = headers["x-atlas-nonce"]
        Ed25519PublicKey.from_public_bytes(key).verify(
            base64.b64decode(reply[SIGNATURE]), canonical_reply(method, target, self.id, nonce, body, status, "1.1", response=content)
        )
        return status, json.loads(content)


@pytest.fixture
def home(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    relay = Relay("127.0.0.1", 0, world.sock)
    relay.start()
    yield world, relay
    relay.close()
    world.close()


def _pair(world, relay, device_id: str) -> Remote:
    remote = Remote(world, relay.server_address[1], device_id)
    remote.pair(world.client()._json("POST", "/v1/devices/offer"))
    return remote


def test_two_clients_see_one_task_and_a_resend_after_reconnect_makes_no_second_one(home):
    world, relay = home
    phone, tablet, owner = _pair(world, relay, "synthetic-phone-01"), _pair(world, relay, "synthetic-tablet-01"), world.client()
    question, scope = world.question("en-total")
    body = json.dumps({"objective": question, "source_scope": scope, "budget": {"max_seconds": 120, "max_retries": 1}, "idempotency_key": "k" * 32}).encode()
    status, first = phone.call("POST", "/v1/tasks", raw=body)
    assert status == 201
    task = first["task_id"]
    owner.result(task)  # the Mac follows the phone's task to its end

    # the phone never saw the first reply, or the home Mac restarted: it re-sends the saved bytes
    status, again = phone.call("POST", "/v1/tasks", raw=body)
    assert status == 200 and again["task_id"] == task
    relay.close()
    assert world.cores[-1].close()
    world.build().start()
    relay = Relay("127.0.0.1", 0, world.sock)
    relay.start()
    try:
        phone.port = tablet.port = relay.server_address[1]
        status, later = phone.call("POST", "/v1/tasks", raw=body)
        assert status == 200 and later["task_id"] == task
        found = owner._json("POST", "/v1/conversations/search", {"query": "", "view": "all"})["items"]
        assert [item["task_id"] for item in found] == [task]

        # another device cannot see it, and the Core does not let the owner pass on a task a device created
        assert tablet.call("GET", f"/v1/tasks/{task}")[0] == 404
        with pytest.raises(atlas_client.ClientError):
            owner._json("POST", "/v1/handoffs/share", {"task_id": task, "device_id": tablet.id})
    finally:
        relay.close()


def test_two_devices_view_the_same_owner_task_and_result_once_shared(home):
    world, relay = home
    phone, tablet, owner = _pair(world, relay, "synthetic-phone-01"), _pair(world, relay, "synthetic-tablet-01"), world.client()
    task = owner.ask(*world.question("en-total"))
    owner.result(task)
    seen = []
    for device in (phone, tablet):
        assert device.call("POST", "/v1/handoffs/read", {"task_id": task})[0] == 404
        owner._json("POST", "/v1/handoffs/share", {"task_id": task, "device_id": device.id})
        status, shared = device.call("POST", "/v1/handoffs/read", {"task_id": task})
        assert status == 200 and [h["task_id"] for h in device.call("GET", "/v1/handoffs")[1]["handoffs"]] == [task]
        seen.append(shared["answer"])
    assert seen[0] == seen[1] and seen[0]["task_id"] == task and "1250.50" in seen[0]["answer"]


def test_the_owner_sees_the_inventory_and_revocation_ends_one_devices_access_only(home):
    world, relay = home
    phone, tablet, owner = _pair(world, relay, "synthetic-phone-01"), _pair(world, relay, "synthetic-tablet-01"), world.client()
    listed = {d["device_id"]: d["revoked"] for d in owner._json("GET", "/v1/devices")["devices"]}
    assert listed == {phone.id: False, tablet.id: False}
    assert phone.call("GET", "/v1/index/status")[0] == 200
    owner._json("POST", "/v1/devices/revoke", {"device_id": phone.id})
    status, refusal = phone.call("GET", "/v1/index/status")  # the refusal is itself signed by the pinned Core
    assert status == 403 and refusal["code"] == "forbidden"
    assert tablet.call("GET", "/v1/index/status")[0] == 200
    assert {d["device_id"]: d["revoked"] for d in owner._json("GET", "/v1/devices")["devices"]} == {phone.id: True, tablet.id: False}


def test_a_paired_device_cannot_manage_devices_or_read_decision_history(home):
    """Owner decision (27 Dec 2026): the owner's enrolled phone may list and approve pending actions; device management and history stay owner-only."""
    world, relay = home
    phone = _pair(world, relay, "synthetic-phone-01")
    for method, target, value in (
        ("POST", "/v1/actions/decisions", {"query": ""}),
        ("POST", "/v1/conversations/search", {"query": "", "view": "all"}),
        ("POST", "/v1/devices/offer", None),
        ("GET", "/v1/devices", None),
    ):
        assert phone.call(method, target, value)[0] == 403, target
    assert phone.call("GET", "/v1/actions/pending", None)[0] != 403


def test_an_approved_action_sent_again_after_a_lost_reply_happens_once(home):
    """The Mac client's execution key is derived from the approval, so a resend is the same action."""
    world, _relay = home
    owner = world.client()
    payload = {"to": "alex@example.invalid", "event": "e1"}
    asked = owner.act("calendar.send_invitation", payload)
    approval = asked["approval_id"]
    assert [i["approval_id"] for i in owner._json("GET", "/v1/actions/pending")["items"]] == [approval]
    reviewed = owner._json("POST", "/v1/actions/pending/review", {"approval_id": approval})
    assert reviewed["outcome"]["exact_payload"] == payload
    assert owner.approve(approval) is True
    send = {
        "action": "calendar.send_invitation",
        "payload": payload,
        "approval_id": approval,
        "idempotency_key": hashlib.sha256(("atlas-approved-action:" + approval).encode()).hexdigest(),
    }
    first, again = owner._json("POST", "/v1/actions", send), owner._json("POST", "/v1/actions", send)
    assert first["status"] == "done" and again["status"] == "done" and world.sent == [payload]


def test_an_unreachable_home_is_an_error_never_a_result(home):
    world, _relay = home
    lost = atlas_client.AtlasClient(str(world.sock.parent / "absent.sock"), world.key, OWNER, clock=world.clock)
    with pytest.raises(atlas_client.ClientError) as error:
        lost.ask(*world.question("en-total"))
    assert error.value.code == "connection"


def test_the_swift_client_names_only_routes_the_contract_serves():
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "apps" / "AtlasClient" / "Sources").rglob("*.swift"))
    used = {re.sub(r"\\\(\w+\)", "{}", route) for route in re.findall(r'"(/v1/[^"?]*)"', source)} - {"/v1/"}
    served = yaml.safe_load((ROOT / "core" / "contracts" / "openapi-1.1.yaml").read_text(encoding="utf-8"))["paths"]
    missing = used - {re.sub(r"\{\w+\}", "{}", route) for route in served}
    assert used and not missing, missing
