"""Authenticated device replies, verified with the exact key the phone pins."""

import base64
import json
from datetime import timedelta

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.identity import H_NONCE, H_VERSION, sign_request
from atlas_core.reply_proof import PUBLIC_KEY, SIGNATURE, WANT, canonical_reply

PHONE = "phone-device-0001"
PATH = "/v1/index/status"


def _request(world, method="GET", path=PATH, data=b"", *, wants=True):
    headers = sign_request(world.device_key, PHONE, method, path, data, world.clock(), version="1.1")
    if wants:
        headers[WANT] = "v1"
    return Request(method, path, headers, data)


def _message(request, reply):
    return canonical_reply(
        request.method, request.target, PHONE, request.headers[H_NONCE], request.body, reply.status, reply.headers[H_VERSION], response=reply.body
    )


def test_device_response_binds_exact_request_and_response_and_verifies_against_core_identity(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        request = _request(world)
        reply = core.api.handle(request)
        assert reply.status == 200 and reply.headers[H_VERSION] == "1.1"
        key = base64.b64decode(reply.headers[PUBLIC_KEY], validate=True)
        proof = base64.b64decode(reply.headers[SIGNATURE], validate=True)
        public = Ed25519PublicKey.from_public_bytes(key)
        public.verify(proof, _message(request, reply))
        with pytest.raises(InvalidSignature):
            public.verify(proof, canonical_reply("GET", PATH, PHONE, "another-nonce", b"", 200, "1.1", response=reply.body))
        with pytest.raises(InvalidSignature):
            public.verify(proof, canonical_reply("GET", PATH, PHONE, request.headers[H_NONCE], b"", 200, "1.1", response=b"{}"))
        after = core.api.handle(_request(world, wants=False))
        assert SIGNATURE not in after.headers and PUBLIC_KEY not in after.headers
    finally:
        world.close()


def test_a_genuine_scope_refusal_is_authenticated_too_and_late_clock_refusal_never_looks_like_success(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        private = _request(world, path="/v1/actions/pending")
        restricted = core.api.handle(private)
        assert restricted.status == 403
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(restricted.headers[PUBLIC_KEY]))
        pub.verify(base64.b64decode(restricted.headers[SIGNATURE]), _message(private, restricted))
        stale = _request(world)
        world.clock.now += timedelta(hours=2)
        timing = core.api.handle(stale)
        assert timing.status in (401, 403)
        pub.verify(base64.b64decode(timing.headers[SIGNATURE]), _message(stale, timing))
    finally:
        world.close()


def test_revoked_after_signing_gets_a_new_authenticated_wire_refusal(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        request = _request(world)
        pending = core.api.handle(request)
        assert pending.status == 200
        core.clients.revoke(PHONE)
        wire = pending.for_delivery()
        assert wire.status == 403 and wire.body != pending.body
        key = base64.b64decode(pending.headers[PUBLIC_KEY], validate=True)
        proof = base64.b64decode(wire.headers[SIGNATURE], validate=True)
        assert wire.headers[PUBLIC_KEY] == pending.headers[PUBLIC_KEY]
        Ed25519PublicKey.from_public_bytes(key).verify(proof, _message(request, wire))
    finally:
        world.close()


def test_a_paired_device_gets_a_signed_reply_for_the_events_of_its_own_task_with_follow_0(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        body = {
            "objective": "Synthetic question",
            "source_scope": ["documents"],
            "idempotency_key": "followzero000001",
            "budget": {"max_seconds": 60, "max_retries": 0},
        }
        made = core.api.handle(_request(world, "POST", "/v1/tasks", json.dumps(body).encode()))
        assert made.status == 201, made.body
        request = _request(world, path=f"/v1/tasks/{json.loads(made.body)['task_id']}/events?after=0&follow=0")
        reply = core.api.handle(request).for_delivery()
        assert reply.status == 200 and reply.stream is None
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(reply.headers[PUBLIC_KEY], validate=True))
        public.verify(base64.b64decode(reply.headers[SIGNATURE], validate=True), _message(request, reply))
    finally:
        world.close()
