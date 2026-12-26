"""Owner-only, encrypted recoverable approval previews against simulated services."""

from __future__ import annotations

import json

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.connectors import MemorySecrets
from atlas_core.identity import sign_request

LIST = "/v1/actions/pending"
REVIEW = LIST + "/review"
PAYLOAD = {"to": "alex@example.invalid", "event": "synthetic-event"}


def _request(call, key="original-request", approval=None, action="calendar.send_invitation", payload=PAYLOAD):
    body = {"action": action, "payload": payload, "idempotency_key": key}
    if approval is not None:
        body["approval_id"] = approval
    return call("POST", "/v1/actions", body)


def test_an_exact_private_draft_can_be_reopened_after_restart_and_sent_only_once(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        offered = _request(call)
        approval = offered["approval_id"]
        assert offered["status"] == "needs_approval" and world.sent == []

        core.close()
        core = world.build()
        call = _api(world, core)
        assert call("GET", LIST, status=401, signed=False)["code"] == "unauthenticated"
        assert call("GET", LIST)["items"][0]["approval_id"] == approval
        assert PAYLOAD["to"] not in json.dumps(call("GET", LIST))
        assert call("POST", REVIEW, {"approval_id": approval}) == {"action": "calendar.send_invitation", "outcome": offered}
        assert world.sent == []
        for method, route, body in (("GET", LIST, b""), ("POST", REVIEW, json.dumps({"approval_id": approval}).encode())):
            headers = sign_request(world.device_key, "phone-device-0001", method, route, body, world.clock(), version="1.1")
            assert core.api.handle(Request(method, route, headers, body)).status == 403
        assert call("POST", "/v1/actions/approve", {"approval_id": approval})["granted"]
        result = _request(call, "exact-owner-action", approval)
        assert result["status"] == "done" and world.sent == [PAYLOAD]
        assert _request(call, "exact-owner-action", approval) == result and world.sent == [PAYLOAD]
        assert call("GET", LIST)["items"] == []
        assert call("POST", REVIEW, {"approval_id": approval}, status=404)["code"] == "not_found"
        core.close()
        core = world.build()
        call = _api(world, core)
        history = call("POST", "/v1/actions/decisions", {"query": "calendar used"})
        assert [row["approval_id"] for row in history["items"]] == [approval]
        assert history["items"][0]["state"] == "used" and PAYLOAD["to"] not in json.dumps(history)
        assert call("POST", "/v1/actions/decisions", {"query": "example.invalid"})["items"] == []
    finally:
        world.close()


def test_declined_and_expired_drafts_vanish_and_do_not_gain_authority(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        refused = _request(call, "decline-demo-id")["approval_id"]
        expires = _request(call, "expires-demo-id")["approval_id"]
        assert call("POST", "/v1/actions/approve", {"approval_id": refused, "decision": "decline"})["declined"]
        assert call("POST", REVIEW, {"approval_id": refused}, status=404)["code"] == "not_found"
        world.clock.advance(86_400)
        assert call("GET", LIST)["items"] == []
        assert call("POST", "/v1/actions/approve", {"approval_id": expires}) == {"granted": False}
        history = call("POST", "/v1/actions/decisions", {"query": ""})["items"]
        assert {row["approval_id"]: row["state"] for row in history} == {refused: "withdrawn", expires: "expired"}
        assert world.sent == []
    finally:
        world.close()


def test_replacing_connector_cannot_reopen_or_use_old_approval(tmp_path):
    class Service:
        def check(self, credentials):
            return "ok"

        def act(self, name, payload, credentials):
            raise AssertionError("an old approval cannot send through a newly linked work service")

    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"work": Service()})
    try:
        core = world.build()
        call = _api(world, core)
        link = {"fields": {"address": "https://example.invalid", "token": "fake"}}
        call("POST", "/v1/connectors/work/connect", link)
        content = {"to": "synthetic-channel", "message": "synthetic"}
        first = _request(call, "old-work-connector", action="work.post_message", payload=content)
        assert first["status"] == "needs_approval"
        approval = first["approval_id"]
        assert call("POST", "/v1/actions/approve", {"approval_id": approval})["granted"]
        assert call("GET", LIST)["items"]
        call("POST", "/v1/connectors/work/disconnect", {})
        call("POST", "/v1/connectors/work/connect", link)
        assert call("GET", LIST)["items"] == []
        assert call("POST", REVIEW, {"approval_id": approval}, status=404)["code"] == "not_found"
        result = _request(call, "old-work-connector-run", approval, "work.post_message", content)
        assert result["status"] == "refused" and result["code"] == "approval_state_changed"
    finally:
        world.close()


def test_exact_read_only_receipt_confirms_interrupted_invite_after_restart_without_resubmitting(tmp_path):
    import hashlib

    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        preview = _request(call)
        approval = preview["approval_id"]
        key = hashlib.sha256(f"atlas-approved-action:{approval}".encode()).hexdigest()
        assert call("POST", "/v1/actions/approve", {"approval_id": approval})["granted"]
        assert call("GET", "/v1/actions/receipts") == {"receipts": []}
        _request(call, key, approval)  # intentionally ignore the submission reply
        assert world.sent == [PAYLOAD]
        core.close()
        core = world.build()
        call = _api(world, core)
        receipt = call("GET", "/v1/actions/receipts")["receipts"][0]
        assert receipt["idempotency_key"] == key and receipt["action"] == "calendar.send_invitation"
        assert receipt["status"] == "done" and receipt["action_id"]
        assert receipt["approval"] == {"reference": approval, "category": preview["category"]}
        target = "/v1/actions/receipts"
        headers = sign_request(world.device_key, "phone-device-0001", "GET", target, b"", world.clock(), version="1.1")
        assert core.api.handle(Request("GET", target, headers)).status == 403
        assert call("GET", target)["receipts"] == [receipt] and world.sent == [PAYLOAD]
    finally:
        world.close()


def test_a_linked_service_cannot_reuse_an_approval_if_its_account_binding_record_is_lost(tmp_path):
    from atlas_core.actions import binding_of

    sent = []

    class Service:
        def check(self, credentials):
            return "ok"

        def act(self, _name, payload, _credentials):
            sent.append(payload)
            return {"done": True, "effect_state": "sent", "effect_reference": "work-fixture", "effect_binding": binding_of("work.post_message", payload)}

    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"work": Service()})
    try:
        core = world.build()
        call = _api(world, core)
        link = {"fields": {"address": "https://example.invalid", "token": "fake"}}
        call("POST", "/v1/connectors/work/connect", link)
        content = {"to": "synthetic-channel", "message": "synthetic"}
        action = "work.post_message"
        approval = _request(call, "missing-work-approval", action=action, payload=content)["approval_id"]
        assert call("POST", "/v1/actions/approve", {"approval_id": approval})["granted"]
        core.operations._approval_queue.prune(approval)
        call("POST", "/v1/connectors/work/disconnect", {})
        call("POST", "/v1/connectors/work/connect", link)
        result = _request(call, "missing-work-dispatch", approval, action, content)
        assert result["status"] == "refused" and result["code"] == "approval_state_changed" and sent == []
        fresh = _request(call, "fresh-work-approval", action=action, payload=content)["approval_id"]
        assert call("POST", "/v1/actions/approve", {"approval_id": fresh})["granted"]
        done = _request(call, "fresh-work-dispatch", fresh, action, content)
        assert done["status"] == "done" and sent == [content]
    finally:
        world.close()


def test_loss_of_owner_during_lookup_cannot_grant_a_private_approval(tmp_path, monkeypatch):
    from test_first_use_workflow import CLIENT

    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        approval = _request(call)["approval_id"]
        ops = core.operations
        may_use = ops._approval_queue.may_use

        def revoke_after_lookup(identity):
            checked = may_use(identity)
            core.clients.revoke(CLIENT)
            return checked

        monkeypatch.setattr(ops._approval_queue, "may_use", revoke_after_lookup)
        result = call("POST", "/v1/actions/approve", {"approval_id": approval}, status=403)
        assert result["code"] == "forbidden"
        assert not ops._gateway.pending_approval(approval).granted and world.sent == []
    finally:
        world.close()


@pytest.mark.parametrize("event", ["revoked", "shutdown"])
def test_private_pending_approval_details_are_withheld_if_owner_is_no_longer_active(tmp_path, monkeypatch, event):
    from test_first_use_workflow import CLIENT

    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        offered = _request(call)
        approval = offered["approval_id"]
        review = core.operations.review_approval

        def revoke_after_read(identity):
            details = review(identity)
            if event == "revoked":
                core.clients.revoke(CLIENT)
            else:
                core.api.begin_shutdown()
            return details

        monkeypatch.setattr(core.operations, "review_approval", revoke_after_read)
        result = call("POST", REVIEW, {"approval_id": approval}, status=403)
        assert result["code"] == "forbidden" and PAYLOAD["to"] not in json.dumps(result)
        assert not core.operations._gateway.pending_approval(approval).granted and world.sent == []
    finally:
        world.close()
