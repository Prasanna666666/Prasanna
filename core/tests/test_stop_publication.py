"""Stop is permanent even when an answer was verified a moment earlier."""

from __future__ import annotations

import pytest
from conftest import request
from test_app import World
from test_first_use_workflow import CLIENT, _api

from atlas_core.service import SimulatedCrash


@pytest.mark.parametrize("mode", ["finalize", "restart", "expiry"])
def test_stop_after_verification_never_publishes_the_answer(tmp_path, monkeypatch, mode):
    world = World(tmp_path)
    try:
        world.clients.register(CLIENT, world.key.public_key(), owner=True)
        core = world.build()
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        question, scope = world.question("en-total")
        call = _api(world, core)
        task_id = call("POST", "/v1/tasks", request(scope=scope, objective=question), status=201)["task_id"]
        target = f"/v1/tasks/{task_id}"
        fault = type(core.service._d.faults).hit

        def stop_before_commit(self, boundary):
            if boundary == "before:final":
                assert call("POST", f"{target}/cancel")["cancel_requested"]
                if mode == "restart":
                    raise SimulatedCrash(boundary)
                if mode == "expiry":
                    world.clock.advance(3600)
                    assert core.service.expire_due() == []
            fault(self, boundary)

        monkeypatch.setattr(type(core.service._d.faults), "hit", stop_before_commit)
        if mode == "restart":
            with pytest.raises(SimulatedCrash):
                core.service.run(task_id)
            core.close()
            core = world.build()
            core.service.recover()
            call = _api(world, core)
        else:
            assert core.service.run(task_id)["state"] == "cancelled"

        assert call("GET", target)["state"] == "cancelled"
        assert call("GET", f"{target}/receipt")["terminal_state"] == "cancelled"
        call("GET", f"{target}/answer", status=409)
        closing = [event for event in core.tasks.events_after(task_id, 0) if event["type"] in ("error", "final")]
        assert [event["error"]["code"] for event in closing] == ["task_cancelled"]
        assert call("POST", f"{target}/cancel")["state"] == "cancelled"
    finally:
        world.close()


def test_paired_phone_cancels_its_own_task_but_not_another_phones_task(tmp_path):
    import json

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_operations_api import OpsWorld

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents")
        other = Ed25519PrivateKey.generate()
        world.clients.register("phone-other-0001", other.public_key())

        def call(client, key, method, target, payload=None):
            data = b"" if payload is None else json.dumps(payload).encode()
            headers = sign_request(key, client, method, target, data, world.clock(), version="1.1")
            response = core.api.handle(Request(method, target, headers, data))
            return response.status, json.loads(response.body)

        phone = "phone-device-0001", world.device_key
        status, created = call(*phone, "POST", "/v1/tasks", request(scope=["documents"]))
        assert status == 201
        path = f"/v1/tasks/{created['task_id']}"
        assert call("phone-other-0001", other, "POST", f"{path}/cancel")[0] in (403, 404)
        status, stopped = call(*phone, "POST", f"{path}/cancel")
        assert status == 200 and stopped["cancel_requested"]
        core.service.run(created["task_id"])
        assert call(*phone, "GET", path)[1]["state"] == "cancelled"
        assert call(*phone, "GET", f"{path}/answer")[0] == 409
    finally:
        world.close()
