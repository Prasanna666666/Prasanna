"""PRD-P02: ordinary interactions answer at once; an expensive answer runs asynchronously and never freezes the conversation.

A model call is held open on purpose. While it is held, the owner's ordinary requests (consent, search, task status, a second ask) must still
answer, each well inside a bound measured here. This is a synthetic measurement on this machine, not the PRD-Q01 target-machine timing."""

from __future__ import annotations

import base64
import threading
import time

from conftest import request
from test_app import World
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

ORDINARY_BOUND_S = 0.5


def test_an_ask_returns_at_once_and_ordinary_requests_answer_while_the_model_is_busy(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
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

        def slow_complete(*args, **kwargs):
            entered.set()
            release.wait(10)
            return real_complete(*args, **kwargs)

        world.runtime.complete = slow_complete
        started = time.monotonic()
        task = call("POST", "/v1/tasks", request(scope=["documents"], objective="When is the synthetic boiler service due?"), status=201)
        assert time.monotonic() - started < ORDINARY_BOUND_S and task["state"] != "completed"  # the ask is accepted, not answered inline

        worker = threading.Thread(target=core.service.run, args=(task["task_id"],), daemon=True)
        worker.start()
        assert entered.wait(10), "the model was never reached"

        timings = {}
        for name, method, route, body in [
            ("consent", "GET", "/v1/consent", None),
            ("search", "POST", "/v1/library/search", {"query": "boiler service", "scope": ["documents"]}),
            ("status", "GET", f"/v1/tasks/{task['task_id']}", None),
            ("index", "GET", "/v1/index/status", None),
        ]:
            t0 = time.monotonic()
            call(method, route, body)
            timings[name] = time.monotonic() - t0
        assert all(t < ORDINARY_BOUND_S for t in timings.values()), timings
        assert call("GET", f"/v1/tasks/{task['task_id']}")["state"] not in {"completed", "failed"}  # still working, and the conversation was not frozen

        release.set()
        worker.join(10)
        assert not worker.is_alive()
        assert call("GET", f"/v1/tasks/{task['task_id']}")["state"] in {"completed", "failed"}
    finally:
        world.close()
