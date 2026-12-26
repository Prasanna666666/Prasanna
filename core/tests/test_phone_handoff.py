"""One owner-selected device can follow a handoff without inheriting task control."""

import json

from conftest import request, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_operations_api import OpsWorld
from test_trip_preparation import call

from atlas_core.api import Request
from atlas_core.contracts import validate

SHARE = "/v1/handoffs/share"
READ = "/v1/handoffs/read"
DEVICE = "phone-device-0001"


def prepare(world, core):
    world.enable(core, "documents")
    index = core.indexes["documents"]
    index.scan()
    while index.run()["pending"]:
        pass
    question, scope = world.question("en-total")
    body = request(scope=scope, objective=question)
    status, summary = call(world, core, "POST", "/v1/tasks", body)
    assert status == 201
    return summary["task_id"]


def test_exact_paired_phone_reads_shared_task_after_restart_without_becoming_its_creator(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        extra = Ed25519PrivateKey.generate()
        world.clients.register("phone-device-0002", extra.public_key(), owner=False)
        task = prepare(world, core)
        share = {"task_id": task, "device_id": DEVICE}
        assert call(world, core, "POST", SHARE, share, device=True)[0] == 403
        assert call(world, core, "POST", SHARE, share)[0] == 200
        assert call(world, core, "GET", "/v1/handoffs", device=True)[1]["handoffs"][0]["task_id"] == task
        queued = call(world, core, "POST", READ, {"task_id": task}, device=True)[1]
        assert queued["state"] == "queued" and queued["answer"] is None
        assert call(world, core, "POST", f"/v1/tasks/{task}/cancel", device=True)[0] == 404
        assert call(world, core, "GET", f"/v1/tasks/{task}", device=True)[0] == 404
        body = json.dumps({"task_id": task}).encode()
        other = signed(extra, "POST", READ, body, world.clock(), client="phone-device-0002", version="1.1")
        assert core.api.handle(Request("POST", READ, other, body)).status == 404
        assert core.service.run(task)["state"] == "completed"
        assert core.close()
        core = world.build()
        status, completed = call(world, core, "POST", READ, {"task_id": task}, device=True)
        assert status == 200 and completed["state"] == "completed" and "1250.50" in completed["answer"]["answer"]
        assert completed["task_id"] == completed["answer"]["task_id"] == task
        validate("HandoffRead", completed, "1.1")
        assert call(world, core, "POST", "/v1/handoffs/revoke", {"task_id": task})[1] == {"revoked": True}
        assert call(world, core, "POST", READ, {"task_id": task}, device=True)[0] == 404
        assert call(world, core, "GET", "/v1/handoffs", device=True)[1]["handoffs"] == []
    finally:
        world.close()


def test_handoff_expires_and_does_not_inherit_changed_source_grants(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        task = prepare(world, core)
        share = {"task_id": task, "device_id": DEVICE}
        assert call(world, core, "POST", SHARE, share)[0] == 200
        world.clock.advance(15 * 60)
        assert call(world, core, "POST", READ, {"task_id": task}, device=True)[0] == 404
        assert call(world, core, "POST", SHARE, share)[0] == 200
        core.designation.withdraw("documents", "withdraw-docs-during-handoff")
        world.enable(core, "documents")
        assert call(world, core, "POST", READ, {"task_id": task}, device=True)[0] == 404
        assert call(world, core, "GET", "/v1/handoffs", device=True)[1] == {"handoffs": [], "more": False}
    finally:
        world.close()


def test_restricted_task_scope_cannot_be_handed_off_even_if_owner_asks(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        submitted = request(scope=["health"], objective="Do not copy this private question to a phone.")
        status, task = call(world, core, "POST", "/v1/tasks", submitted)
        assert status == 201
        assert call(world, core, "POST", SHARE, {"task_id": task["task_id"], "device_id": DEVICE})[0] == 403
        assert call(world, core, "GET", "/v1/handoffs", device=True)[1] == {"handoffs": [], "more": False}
    finally:
        world.close()


def test_handoff_drops_a_completed_answer_if_owner_revokes_during_the_read(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        task = prepare(world, core)
        assert call(world, core, "POST", SHARE, {"task_id": task, "device_id": DEVICE})[0] == 200
        assert core.service.run(task)["state"] == "completed"
        previous = core.service.answer_v11

        def revoke_after_answer(task_id):
            finished = previous(task_id)
            core.service.revoke_handoff(task_id)
            return finished

        monkeypatch.setattr(core.service, "answer_v11", revoke_after_answer)
        status, denied = call(world, core, "POST", READ, {"task_id": task}, device=True)
        assert status == 404 and "answer" not in denied
    finally:
        world.close()


def test_handoff_cannot_be_committed_if_the_exact_phone_is_revoked_during_scope_checks(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        task = prepare(world, core)
        before = core.service._handoff_grants

        def revoke_phone(scope, when):
            grants = before(scope, when)
            core.clients.revoke(DEVICE)
            return grants

        monkeypatch.setattr(core.service, "_handoff_grants", revoke_phone)
        assert call(world, core, "POST", SHARE, {"task_id": task, "device_id": DEVICE})[0] == 404
        assert core.tasks.handoffs(DEVICE, world.clock(), task) == []
    finally:
        world.close()


def test_no_handoff_answer_leaves_after_revocation_during_json_serialization(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        task = prepare(world, core)
        assert call(world, core, "POST", SHARE, {"task_id": task, "device_id": DEVICE})[0] == 200
        assert core.service.run(task)["state"] == "completed"
        reply = core.api._reply

        def revoke_as_report_is_built(status, value, contract, version="1.0"):
            response = reply(status, value, contract, version)
            if contract == "HandoffRead":
                assert b"1250.50" in response.body
                core.service.revoke_handoff(task)
            return response

        monkeypatch.setattr(core.api, "_reply", revoke_as_report_is_built)
        status, denied = call(world, core, "POST", READ, {"task_id": task}, device=True)
        assert status == 404 and "answer" not in denied
        assert call(world, core, "GET", "/v1/handoffs", device=True)[1] == {"handoffs": [], "more": False}
    finally:
        world.close()


def test_handoff_list_does_not_send_an_old_question_after_loss_of_its_source_scope(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        task = prepare(world, core)
        assert call(world, core, "POST", SHARE, {"task_id": task, "device_id": DEVICE})[0] == 200
        reply = core.api._reply

        def revoke_as_list_is_built(status, value, contract, version="1.0"):
            response = reply(status, value, contract, version)
            if contract == "HandoffList" and value["handoffs"]:
                core.designation.withdraw("documents", "phone-list-grant-loss")
            return response

        monkeypatch.setattr(core.api, "_reply", revoke_as_list_is_built)
        assert call(world, core, "GET", "/v1/handoffs", device=True) == (200, {"handoffs": [], "more": False})
    finally:
        world.close()
