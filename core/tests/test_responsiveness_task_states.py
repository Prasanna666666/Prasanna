"""PRD-P02: while an expensive task is held, its checkpoint is reported truthfully, a second ask and a Stop answer at once, and a Stop ends the task as cancelled.

Synthetic model call held open on this machine; the target-machine timing stays PRD-Q01."""

from __future__ import annotations

import base64
import threading
import time

from conftest import KEY, request
from test_app import World
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

from atlas_core.connectors import MemorySecrets

ORDINARY_BOUND_S = 0.5


def _held_task(tmp_path, extra=None):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    world.extra.update(extra or {})
    core = world.build()
    call = _api(world, core)
    public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
    call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
    (world.docs / "synthetic-note.txt").write_text("The synthetic boiler service is due on 2026-12-30.", encoding="utf-8")
    world.os.set("documents", "granted")
    call("POST", "/v1/consent", {"sources": ["documents"]}, status=201)
    index = core.indexes["documents"]
    index.scan()
    while index.run(20)["pending"]:
        pass
    entered, release = threading.Event(), threading.Event()
    real_complete = world.runtime.complete
    calls = []

    def slow_complete(*args, **kwargs):
        calls.append(1)
        entered.set()
        release.wait(10)
        return real_complete(*args, **kwargs)

    world.runtime.complete = slow_complete
    task = call("POST", "/v1/tasks", request(scope=["documents"], objective="When is the synthetic boiler service due?"), status=201)
    worker = threading.Thread(target=core.service.run, args=(task["task_id"],), daemon=True)
    worker.start()
    assert entered.wait(10), "the model was never reached"
    return world, core, call, task, release, worker, calls


def test_a_held_task_reports_its_checkpoint_and_no_answer_within_the_bound(tmp_path):
    world, _core, call, task, release, worker, _ = _held_task(tmp_path)
    try:
        started = time.monotonic()
        record = call("GET", f"/v1/tasks/{task['task_id']}")
        assert time.monotonic() - started < ORDINARY_BOUND_S
        assert record["state"] == "running" and record["checkpoint_step"] == "policy_checked"
        assert "answer" not in record and record["terminal_reason"] == "none"  # progress is reported, no answer is fabricated
    finally:
        release.set()
        worker.join(10)
        world.close()


def test_a_second_ask_is_accepted_at_once_while_the_first_is_held(tmp_path):
    world, _core, call, task, release, worker, calls = _held_task(tmp_path)
    try:
        started = time.monotonic()
        second = call("POST", "/v1/tasks", request(scope=["documents"], key="idem-key-0002", objective="A second synthetic question?"), status=201)
        assert time.monotonic() - started < ORDINARY_BOUND_S
        assert second["task_id"] != task["task_id"] and second["state"] != "completed"
        assert len(calls) == 1  # the second ask is queued, not run inline on the held model
    finally:
        release.set()
        worker.join(10)
        world.close()


def test_a_stop_while_the_model_is_held_answers_at_once_and_ends_cancelled(tmp_path):
    world, _core, call, task, release, worker, calls = _held_task(tmp_path)
    try:
        started = time.monotonic()
        call("POST", f"/v1/tasks/{task['task_id']}/cancel", {}, status=200)
        assert time.monotonic() - started < ORDINARY_BOUND_S
        release.set()
        worker.join(10)
        assert not worker.is_alive()
        final = call("GET", f"/v1/tasks/{task['task_id']}")
        assert (final["state"], final["terminal_reason"]) == ("cancelled", "cancelled")
        assert len(calls) == 1
    finally:
        release.set()
        worker.join(10)
        world.close()


class HeldConnector:
    """Synthetic connector adapter whose read is held open until the test releases it."""

    def __init__(self):
        self.entered, self.release, self.reads = threading.Event(), threading.Event(), []

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        self.reads.append(scope)
        self.entered.set()
        self.release.wait(10)
        return {"fixture": "held-connector-result"}

    def act(self, action, payload, credentials):
        raise AssertionError("a read must not call the action endpoint")


def test_an_ask_and_a_stop_are_answered_at_once_while_a_connector_call_is_held(tmp_path):
    home = HeldConnector()
    world, core, call, task, release, worker, calls = _held_task(
        tmp_path, extra={"edits_key": KEY + "e", "secrets": MemorySecrets(), "connector_adapters": {"home": home}}
    )
    reader = None
    try:
        core.connectors.link("home", {"address": "https://example.invalid", "token": "synthetic"})
        reader = threading.Thread(target=core.connectors.read, args=("home", "device_state"), daemon=True)
        reader.start()
        assert home.entered.wait(10), "the connector call was never reached"

        timings = {}
        for name, method, route, body, expected in [
            ("connectors", "GET", "/v1/connectors", None, 200),
            ("consent", "GET", "/v1/consent", None, 200),
            ("status", "GET", f"/v1/tasks/{task['task_id']}", None, 200),
        ]:
            t0 = time.monotonic()
            call(method, route, body, status=expected)
            timings[name] = time.monotonic() - t0
        started = time.monotonic()
        second = call("POST", "/v1/tasks", request(scope=["documents"], key="idem-key-0003", objective="A question while the connector is held?"), status=201)
        timings["ask"] = time.monotonic() - started
        started = time.monotonic()
        call("POST", f"/v1/tasks/{task['task_id']}/cancel", {}, status=200)
        timings["stop"] = time.monotonic() - started
        assert all(t < ORDINARY_BOUND_S for t in timings.values()), timings
        assert second["state"] != "completed" and len(calls) == 1 and home.reads == ["device_state"]
        assert reader.is_alive()  # the connector call is still held while the foreground answered

        home.release.set()
        reader.join(10)
        release.set()
        worker.join(10)
        assert not reader.is_alive() and not worker.is_alive()
        assert call("GET", f"/v1/tasks/{task['task_id']}")["terminal_reason"] == "cancelled"
    finally:
        home.release.set()
        release.set()
        if reader is not None:
            reader.join(10)
        worker.join(10)
        world.close()
