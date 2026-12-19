"""Apple account changes hold imported sources across clients and restart without auto-rebinding."""

import json

import pytest
from test_domains import DomainWorld
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.account_review import AccountReview
from atlas_core.api import Request
from atlas_core.errors import CoreError
from atlas_core.identity import sign_request

REVIEW = "/v1/consent/account-review"


def test_owner_account_review_is_durable_and_never_reuses_an_old_source_grant(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        world.enable(core, "notes", "documents")
        grant = core.access.grant_id("notes")
        assert grant is not None and call("GET", REVIEW) == {"pending": False}
        assert call("POST", REVIEW, {"hold": True}) == {"pending": True}
        assert core.access.permitted("documents") and not core.access.permitted("notes")
        assert core.access.os_access("notes") == "unknown"
        assert core.designation.active_grant_ids(world.clock())["notes"] == grant  # still held, not deleted
        call("POST", "/v1/consent", {"sources": ["notes"]}, status=409)
        call("POST", REVIEW, {"hold": False}, status=409)
        assert call("POST", "/v1/library/search", {"query": "passport", "scope": ["notes"]})["results"] == []

        core.close()
        core = world.build()
        call = _api(world, core)
        assert call("GET", REVIEW) == {"pending": True}
        assert not core.access.permitted("notes") and core.access.permitted("documents")
        call("DELETE", f"/v1/consent/{grant}")
        assert call("POST", REVIEW, {"hold": False}) == {"pending": False}
        assert not core.access.permitted("notes")
        granted = call("POST", "/v1/consent", {"sources": ["notes"]}, status=201)
        assert any(x["source_type"] == "notes" and x["grant_id"] != grant and not x["revoked"] for x in granted["grants"])
        assert core.access.permitted("notes")
    finally:
        world.close()


def test_startup_account_hold_precedes_any_paired_request_and_the_pair_cannot_clear_it(tmp_path):
    world = OpsWorld(tmp_path, account_review_on_start=True)
    core = world.build()
    try:
        signed = _api(world, core)
        assert signed("GET", REVIEW) == {"pending": True}
        data = json.dumps({"hold": False}).encode()
        phone = sign_request(world.device_key, "phone-device-0001", "POST", REVIEW, data, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", REVIEW, phone, data)).status == 403
        assert signed("GET", REVIEW) == {"pending": True}
    finally:
        world.close()


def test_failed_persistence_never_clears_a_pending_account_hold(tmp_path, monkeypatch):
    target = tmp_path / "review-state"
    hold = AccountReview(target)
    assert hold.change(True, lambda: False) == {"pending": True}

    def disk_failure(*_):
        raise OSError("fixture")

    monkeypatch.setattr("atlas_core.account_review.write_durably", disk_failure)
    with pytest.raises(CoreError):
        hold.change(False, lambda: True)
    assert hold.pending() and AccountReview(target).pending()


def test_signed_owner_read_uses_the_same_enrollment_until_delivery(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_first_use_workflow import CLIENT

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        call(
            "POST",
            "/v1/actions",
            {
                "action": "notes.create",
                "idempotency_key": "owner-read-fixture",
                "payload": {
                    "id": "private",
                    "title": "Synthetic private note",
                    "date": "2026-12-18",
                    "fields": {"text": "never sent under a replacement identity"},
                },
            },
        )
        old = core.api._reply
        replacement = Ed25519PrivateKey.generate()

        def serialize_then_replace(status, data, contract, version="1.0"):
            reply = old(status, data, contract, version)
            if contract == "RecordList":
                core.clients.remove(CLIENT)
                core.clients.register(CLIENT, replacement.public_key(), owner=True)
            return reply

        monkeypatch.setattr(core.api, "_reply", serialize_then_replace)
        denied = call("GET", "/v1/records/notes", status=403)
        assert denied["code"] == "forbidden" and "never sent" not in repr(denied)
    finally:
        world.close()


def test_open_task_stream_does_not_transfer_to_a_new_enrollment_with_the_same_id(tmp_path):
    from conftest import request
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_first_use_workflow import CLIENT

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        signed = _api(world, core)
        task = signed("POST", "/v1/tasks", request(scope=[], objective="Synthetic task stream fixture"), status=201)
        route = f"/v1/tasks/{task['task_id']}/events"
        headers = sign_request(world.key, CLIENT, "GET", route, b"", world.clock(), version="1.1")
        response = core.api.handle(Request("GET", route, headers, b""))
        assert response.status == 200 and response.stream is not None
        core.clients.remove(CLIENT)
        core.clients.register(CLIENT, Ed25519PrivateKey.generate().public_key(), owner=True)
        assert list(response.stream) == []
    finally:
        world.close()
