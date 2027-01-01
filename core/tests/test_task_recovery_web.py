"""UC-L11: owner-visible recovery from current signed task records, without a new task silo."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from atlas_task_recovery_web import recovery_summary
from conftest import StubModel, World, grant, request
from test_api import Harness

from atlas_core.service import SimulatedCrash
from atlas_core.tasks import TRANSITIONS


class SignedOwner:
    """The real response-validated Core handler with signed local synthetic owner requests."""

    def __init__(self, world):
        self.h = Harness(world)

    def call(self, method, path, body=None):
        return self.h.json(method, path, body, version="1.1")

    def record(self, task):
        status, body = self.call("GET", f"/v1/tasks/{task}")
        assert status == 200 and body["task_id"] == task
        return body

    def submit(self, body):
        status, created = self.call("POST", "/v1/tasks", body)
        assert status in (200, 201)
        return created["task_id"]


def test_recovered_task_resumes_exact_checkpoint_and_existing_identity_after_restart(tmp_path):
    world = World(tmp_path, [grant("documents")])
    body = request(key="recovery-ordinary-01")
    task = SignedOwner(world).submit(body)
    world.faults.armed.add("after:retrieved")
    with pytest.raises(SimulatedCrash):
        world.service.run(task)
    assert world.retriever.calls == ["documents"]
    world.restart()
    owner = SignedOwner(world)
    record = owner.record(task)
    assert record["state"] == "queued" and record["checkpoint_step"] == "retrieved"
    shown = recovery_summary(record)
    assert "Retries recorded: 1 of 2" in shown
    assert "Last recorded checkpoint: retrieval" in shown
    assert "same task" in shown and "queued again" in shown
    assert owner.submit(body) == task  # owner retry of the original request is idempotent
    assert world.store.ids_in(tuple(TRANSITIONS)) == [task]
    assert owner.call("GET", f"/v1/tasks/{task}/answer")[0] == 409
    assert world.service.run(task)["state"] == "completed"
    done = owner.record(task)
    assert "Retries recorded: 1 of 2" in recovery_summary(done)
    assert "task has ended" in recovery_summary(done)
    assert world.retriever.calls == ["documents"]
    assert owner.call("GET", f"/v1/tasks/{task}/answer")[1]["verification"]["status"] == "verified"
    status, receipt = owner.call("GET", f"/v1/tasks/{task}/receipt")
    assert status == 200 and receipt["task_id"] == task and receipt["terminal_state"] == "completed"
    assert world.store.ids_in(tuple(TRANSITIONS)) == [task]
    events = world.store.events_after(task, 0)
    assert [e["type"] for e in events if e["type"] in ("final", "error")] == ["final"]


def test_no_retry_left_after_crash_reports_failure_receipt_not_an_answer(tmp_path):
    world = World(tmp_path, [grant("documents")])
    task = SignedOwner(world).submit(request(key="recovery-ordinary-02", max_retries=0))
    world.faults.armed.add("after:retrieved")
    with pytest.raises(SimulatedCrash):
        world.service.run(task)
    world.restart()
    owner = SignedOwner(world)
    record = owner.record(task)
    assert (record["state"], record["terminal_reason"]) == ("failed", "needs_attention")
    shown = recovery_summary(record)
    assert "retry allowance used" in shown and "No automatic retry is pending" in shown
    assert "Last recorded checkpoint: retrieval" in shown
    assert owner.call("GET", f"/v1/tasks/{task}/answer")[0] == 409
    assert owner.call("GET", f"/v1/tasks/{task}/receipt")[1]["terminal_state"] == "failed"


def test_recovered_partial_result_remains_partial(tmp_path):
    world = World(tmp_path, [grant("documents")], StubModel(mode="extra_figure"))
    task = SignedOwner(world).submit(request(key="recovery-ordinary-03"))
    world.faults.armed.add("after:drafted")
    with pytest.raises(SimulatedCrash):
        world.service.run(task)
    world.restart()
    owner = SignedOwner(world)
    restored = owner.record(task)
    assert restored["state"] == "queued" and "Last recorded checkpoint: draft" in recovery_summary(restored)
    assert world.service.run(task)["state"] == "partially_completed"
    record = owner.record(task)
    assert record["outcome"] == "partial"
    assert "unfinished work" in recovery_summary(record)
    assert owner.call("GET", f"/v1/tasks/{task}/receipt")[1]["terminal_state"] == "partially_completed"
    assert world.retriever.calls == ["documents"] and len(world.model.calls) == 2  # an unproven draft is tried once more (DECISIONS 31 Dec, item 2)


def test_timeout_after_recovery_preserves_current_checkpoint_and_never_promotes_draft(tmp_path):
    world = World(tmp_path, [grant("documents")])
    task = SignedOwner(world).submit(request(key="recovery-ordinary-04", seconds=120))
    world.faults.armed.add("after:retrieved")
    with pytest.raises(SimulatedCrash):
        world.service.run(task)
    world.restart()
    world.clock.advance(121)
    assert world.service.expire_due() == [task]
    owner = SignedOwner(world)
    record = owner.record(task)
    assert record["state"] == "expired" and "task has ended" in recovery_summary(record)
    assert "Last recorded checkpoint: retrieval" in recovery_summary(record)
    assert owner.call("GET", f"/v1/tasks/{task}/answer")[0] == 409
    assert owner.call("GET", f"/v1/tasks/{task}/receipt")[1]["terminal_state"] == "expired"


def test_recovering_task_does_not_block_independent_foreground_acknowledgement(tmp_path):
    world = World(tmp_path, [grant("documents")])
    task = SignedOwner(world).submit(request(key="recovery-ordinary-05"))
    world.faults.armed.add("after:retrieved")
    with pytest.raises(SimulatedCrash):
        world.service.run(task)
    world.restart()
    entered, release = Event(), Event()

    def hold():
        entered.set()
        if not release.wait(5):
            raise RuntimeError("test model not released")

    world.model.on_call = hold
    with ThreadPoolExecutor(max_workers=2) as workers:
        recovered = workers.submit(world.service.run, task)
        try:
            assert entered.wait(3)
            owner = SignedOwner(world)
            shown = recovery_summary(owner.record(task))
            assert "resumed this same task" in shown
            future = workers.submit(owner.submit, request(key="recovery-ordinary-other"))
            other = future.result(timeout=2)
            assert other != task and owner.record(other)["state"] == "queued"
            assert not release.is_set() and not recovered.done()
        finally:
            release.set()
        assert recovered.result(timeout=4)["state"] == "completed"
    assert world.retriever.calls == ["documents"]


def test_missing_retry_information_does_not_guarantee_recovery():
    assert "Retry information unavailable" in recovery_summary({})
    assert "Retry information unavailable" in recovery_summary({"attempt": -1, "budget": {"max_retries": 2}})
    assert "Retry information unavailable" in recovery_summary({"attempt": 3, "budget": {"max_retries": 2}})
    html = recovery_summary({"attempt": 0, "budget": {"max_retries": 2}, "state": "queued", "checkpoint_step": "<b>bogus</b>"})
    assert "No interrupted retry is recorded" in html and "not reported" in html
    assert "<b>" not in html
