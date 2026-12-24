"""Follow a recovered question through the real, signed history interface."""

from __future__ import annotations

import base64

import pytest
from conftest import KEY, request
from test_app import World
from test_first_use_workflow import CLIENT, _api

from atlas_core.service import SimulatedCrash


def test_history_reopens_the_same_question_after_recovery_and_persists_owner_changes(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code="fixture-setup-history")
    world.extra = {"edits_key": KEY + "e"}  # the Action Gateway, as the app runs it: a deletion is held until approved
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call(
            "POST",
            "/v1/enrol",
            {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": world.bootstrap_code},
            status=201,
            signed=False,
        )
        world.enable(core, "documents")
        docs = core.indexes["documents"]
        docs.scan()
        while docs.run(20)["pending"]:
            pass
        question, scope = world.question("en-total")
        submitted = request(scope=scope, objective=question)
        task_id = call("POST", "/v1/tasks", submitted, status=201)["task_id"]
        target = f"/v1/tasks/{task_id}"
        core.service._d.faults.armed.add("after:verified")
        with pytest.raises(SimulatedCrash):
            core.service.run(task_id)
        call("GET", f"{target}/answer", status=409)
        core.close()
        world.runtime.fail = True  # If recovery starts the work again instead of using the checkpoint, it cannot complete.
        core = world.build()
        assert core.service.recover() == [(task_id, "requeued")]
        call = _api(world, core)
        search = "/v1/conversations/search"
        change = "/v1/conversations/change"

        def history(view="active"):
            return call("POST", search, {"query": question, "view": view})["items"]

        (row,) = history()
        assert (row["task_id"], row["state"], row["answer"]) == (task_id, "queued", "pending")
        assert [item["task_id"] for item in history("pending")] == [task_id]
        assert core.service.run(task_id)["state"] == "completed"
        assert not history("pending")
        (done,) = history()
        assert (done["task_id"], done["answer"]) == (task_id, "ready")
        assert "1250.50" in call("GET", f"{target}/answer")["answer"]
        finals = [event for event in core.tasks.events_after(task_id, 0) if event["type"] == "final"]
        assert len(finals) == 1
        assert call("POST", change, {"task_id": task_id, "change": "pin"})["pinned"]
        assert call("POST", change, {"task_id": task_id, "change": "archive"})["archived"]

        core.close()
        core = world.build()
        call = _api(world, core)
        assert not history()
        (archived,) = history("archived")
        assert archived["task_id"] == task_id and archived["pinned"] and archived["answer"] == "ready"
        delete = {"task_id": task_id, "change": "delete"}
        held = call("POST", change, delete)
        assert (held["status"], held["code"]) == ("needs_approval", "category_3") and history("all")
        assert call("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]})["granted"]
        assert call("POST", change, {**delete, "approval_id": held["approval_id"]})["deleted"]
        assert not history("all")
        call("GET", f"{target}/answer", status=404)
        mark = dict(core.tasks._conn.execute("SELECT key_mark, erased_at FROM deleted_task_requests").fetchone())
        assert set(mark) == {"key_mark", "erased_at"} and len(mark["key_mark"]) == 64
        assert question not in repr(mark) and submitted["idempotency_key"] not in repr(mark) and task_id not in repr(mark)
        core.close()
        core = world.build()
        call = _api(world, core)
        call("POST", "/v1/tasks", submitted, status=409)
        assert not history("all")
        fresh = call("POST", "/v1/tasks", {**submitted, "idempotency_key": "owner-new-question-1"}, status=201)
        assert fresh["task_id"] != task_id  # an intentional new question is still allowed

    finally:
        world.close()
