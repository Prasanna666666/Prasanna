"""Recovered terminal outcomes via the same signed Core routes used by Atlas."""

from __future__ import annotations

import base64
import json

import pytest
from conftest import request
from test_app import World
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

from atlas_core.errors import CoreError
from atlas_core.service import SimulatedCrash


@pytest.mark.parametrize(
    ("mode", "state", "reason", "code"),
    [("expired", "expired", "expired", "task_expired"), ("no_retries", "failed", "needs_attention", "needs_attention")],
)
def test_a_recovered_question_cannot_display_an_unpublished_answer(tmp_path, mode, state, reason, code):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.enable(core, "documents")
        docs = core.indexes["documents"]
        docs.scan()
        while docs.run(20)["pending"]:
            pass
        question, scope = world.question("en-total")
        task_id = call("POST", "/v1/tasks", request(scope=scope, objective=question, max_retries=0, seconds=120), status=201)["task_id"]
        target = f"/v1/tasks/{task_id}"
        core.service._d.faults.armed.add("after:verified")
        with pytest.raises(SimulatedCrash):
            core.service.run(task_id)
        call("GET", f"{target}/answer", status=409)
        unpublished = core.tasks.answer(task_id)
        core.close()
        if mode == "expired":
            world.clock.advance(121)
        core = world.build()
        assert len(core.service.recover()) == 1
        assert core.service.recover() == []
        call = _api(world, core)
        status = call("GET", target)
        assert (status["state"], status["terminal_reason"]) == (state, reason)
        assert call("GET", f"{target}/receipt")["terminal_state"] == state
        (entry,) = call("POST", "/v1/conversations/search", {"query": question, "view": "active"})["items"]
        assert (entry["task_id"], entry["state"], entry["answer"]) == (task_id, state, "none")
        call("GET", f"{target}/answer", status=409)
        with pytest.raises(CoreError):
            core.tasks.answer(task_id)
        closing = [event for event in core.tasks.events_after(task_id, 0) if event["type"] in ("error", "final")]
        assert [event["error"]["code"] for event in closing] == [code]
        _, data = core.tasks.checkpoint(task_id)
        assert "1250.50" not in repr(data)
        # A legacy store can still contain this abandoned envelope; delivery stays closed regardless.
        core.tasks._conn.execute("INSERT INTO answers (task_id, envelope) VALUES (?,?)", (task_id, json.dumps(unpublished)))
        call("GET", f"{target}/answer", status=409)
        (old_entry,) = call("POST", "/v1/conversations/search", {"query": question, "view": "active"})["items"]
        assert old_entry["answer"] == "none"
    finally:
        world.close()
