"""UC-009 and UC-L11 on the Core task path: the orchestrator's supervision of one agent step (timeout, crash, Stop) is what runs retrieval and
drafting, a crashed step is retried a bounded number of times from the durable checkpoint, and the owner's Stop survives a Core restart.

Synthetic fixtures only (conftest)."""

from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
from conftest import T0, World, grant, request

from atlas_core.errors import CoreError
from atlas_core.orchestrator import supervise
from atlas_core.service import SimulatedCrash

RELEASE = threading.Event()  # set at teardown so an abandoned (blocked) stub step thread can end


@pytest.fixture(autouse=True)
def _release_blocked_steps():
    RELEASE.clear()
    yield
    RELEASE.set()


def _errors(w: World, task_id: str) -> list[str]:
    return [e["error"]["code"] for e in w.store.events_after(task_id, 0) if e["type"] == "error"]


def _finals(w: World, task_id: str) -> int:
    return sum(1 for e in w.store.events_after(task_id, 0) if e["type"] == "final")


class Crashing:
    """Raises a plain (non-Core) exception the first `times` calls: a crashed worker or adapter."""

    def __init__(self, times: int) -> None:
        self.times, self.calls = times, 0

    def __call__(self, *_: object) -> None:
        self.calls += 1
        if self.calls <= self.times:
            raise RuntimeError("synthetic worker crash")


# ---- the orchestrator's step supervision -------------------------------------------------------------------------------------------------------------
def test_supervise_returns_the_value_keeps_a_crash_and_expires_a_late_or_blocked_step():
    deadline = T0 + timedelta(seconds=10)
    assert (supervise(lambda: 7, deadline=deadline, clock=lambda: T0).kind, supervise(lambda: 7, deadline=deadline, clock=lambda: T0).value) == ("ok", 7)
    crashed = supervise(lambda: 1 / 0, deadline=deadline, clock=lambda: T0)
    assert crashed.kind == "crashed" and isinstance(crashed.error, ZeroDivisionError)
    now = [T0]

    def late() -> int:
        now[0] = deadline + timedelta(seconds=1)
        return 1

    assert supervise(late, deadline=deadline, clock=lambda: now[0]).kind == "expired"  # returned after its deadline: never "ok"
    blocked_now = [T0]

    def blocked() -> None:
        blocked_now[0] = deadline + timedelta(seconds=1)
        RELEASE.wait(30)

    started = time.monotonic()
    assert supervise(blocked, deadline=deadline, clock=lambda: blocked_now[0]).kind == "expired"
    assert time.monotonic() - started < 5  # abandoned at the deadline, not waited for


def test_supervise_honours_the_owners_cancel_while_the_step_is_blocked():
    flag = threading.Event()
    threading.Timer(0.1, flag.set).start()
    started = time.monotonic()
    done = supervise(lambda: RELEASE.wait(30), deadline=T0 + timedelta(seconds=60), cancelled=flag.is_set, clock=lambda: T0)
    assert done.kind == "cancelled" and time.monotonic() - started < 5


# ---- UC-L11: a crashed or timed-out agent step on the Core task path ----------------------------------------------------------------------------------
def test_a_crashed_retrieval_step_is_retried_from_its_checkpoint_and_then_completes(tmp_path):
    w = World(tmp_path, [grant("documents")])
    crash = Crashing(1)
    w.retriever.on_search = crash
    record, _ = w.service.submit(request())
    final = w.service.run(record["task_id"])
    assert final["state"] == "completed" and final["attempt"] == 1 and crash.calls == 2
    states = [e["state"] for e in w.store.events_after(record["task_id"], 0) if e["type"] == "state"]
    assert states.count("queued") == 2 and states[-1] == "completed"  # queued at submit, queued again for the one retry
    assert _finals(w, record["task_id"]) == 1 and _errors(w, record["task_id"]) == []


def test_a_crashed_draft_is_retried_without_searching_again(tmp_path):
    w = World(tmp_path, [grant("documents")])
    crash = Crashing(1)
    w.model.on_call = crash
    record, _ = w.service.submit(request())
    final = w.service.run(record["task_id"])
    assert final["state"] == "completed" and final["attempt"] == 1
    assert w.retriever.calls == ["documents"] and len(w.model.calls) == 2  # the retrieved passages were reused from the checkpoint


def test_a_step_that_keeps_crashing_is_retried_a_bounded_number_of_times_then_ends_as_needs_attention_never_completed(tmp_path):
    w = World(tmp_path, [grant("documents")])
    crash = Crashing(10**6)
    w.model.on_call = crash
    record, _ = w.service.submit(request(max_retries=2))
    final = w.service.run(record["task_id"])
    assert (final["state"], final["terminal_reason"], final["attempt"]) == ("failed", "needs_attention", 2)
    assert crash.calls == 3  # the first try and exactly max_retries retries, no loop
    assert _errors(w, record["task_id"]) == ["needs_attention"] and _finals(w, record["task_id"]) == 0
    with pytest.raises(CoreError):
        w.service.answer(record["task_id"])  # no answer exists to be shown as if it were one
    assert not any("synthetic worker crash" in line for line in w.lines)  # the crash text is never logged


def test_a_model_step_still_running_at_the_deadline_ends_the_task_as_expired_and_its_late_answer_is_discarded(tmp_path):
    w = World(tmp_path, [grant("documents")])

    step_returned = threading.Event()

    def hang() -> None:
        w.clock.advance(600)  # the task's 120-second budget runs out while the model is still working
        RELEASE.wait(30)
        step_returned.set()

    w.model.on_call = hang
    record, _ = w.service.submit(request(seconds=120))
    started = time.monotonic()
    final = w.service.run(record["task_id"])
    assert time.monotonic() - started < 10  # the worker is not held by the blocked step
    assert (final["state"], final["terminal_reason"]) == ("expired", "expired")
    assert _errors(w, record["task_id"]) == ["task_expired"] and _finals(w, record["task_id"]) == 0
    RELEASE.set()  # the abandoned step now returns: nothing it produced is used
    assert step_returned.wait(10), "the abandoned step never returned"
    assert w.store.record(record["task_id"])["state"] == "expired" and w.store.checkpoint(record["task_id"])[0] == "retrieved"


def test_a_crash_after_the_deadline_is_expired_and_a_crash_after_stop_is_cancelled_never_failed(tmp_path):
    w = World(tmp_path, [grant("documents")])

    def late_crash() -> None:
        w.clock.advance(600)
        raise RuntimeError("synthetic worker crash")

    w.model.on_call = late_crash
    late = w.run_new(request(key="idem-key-0001", seconds=120))
    assert (late["state"], late["terminal_reason"]) == ("expired", "expired")
    w.clock.now = T0
    w.model.on_call = None
    task, _ = w.service.submit(request(key="idem-key-0002"))

    def stop_then_crash() -> None:
        w.service.cancel(task["task_id"])
        raise RuntimeError("synthetic worker crash")

    w.model.on_call = stop_then_crash
    stopped = w.service.run(task["task_id"])
    assert (stopped["state"], stopped["terminal_reason"]) == ("cancelled", "cancelled") and _errors(w, task["task_id"]) == ["task_cancelled"]


def test_stop_while_a_step_is_blocked_cancels_at_once_without_waiting_for_the_step(tmp_path):
    w = World(tmp_path, [grant("documents")])
    record, _ = w.service.submit(request())
    w.model.on_call = lambda: (threading.Timer(0.1, lambda: w.service.cancel(record["task_id"])).start(), RELEASE.wait(30))
    started = time.monotonic()
    final = w.service.run(record["task_id"])
    assert (final["state"], final["terminal_reason"]) == ("cancelled", "cancelled") and time.monotonic() - started < 10
    assert _errors(w, record["task_id"]) == ["task_cancelled"] and _finals(w, record["task_id"]) == 0


def test_a_simulated_process_death_inside_a_step_is_not_retried_in_process(tmp_path):
    w = World(tmp_path, [grant("documents")])

    def die() -> None:
        raise SimulatedCrash("inside-step")

    w.model.on_call = die
    record, _ = w.service.submit(request())
    with pytest.raises(SimulatedCrash):
        w.service.run(record["task_id"])  # a process death is left to restart recovery, as before
    assert len(w.model.calls) == 1


# ---- UC-009: the owner's Stop is durable across a Core restart --------------------------------------------------------------------------------------
@pytest.mark.parametrize("boundary", ["after:attempt", "mid:retrieved", "after:retrieved", "after:drafted", "mid:verified", "after:verified", "before:final"])
@pytest.mark.parametrize("retries", [0, 2])
def test_a_stop_recorded_before_a_core_restart_ends_the_task_as_cancelled_after_it(tmp_path, boundary, retries):
    w = World(tmp_path, [grant("documents")])
    record, _ = w.service.submit(request(max_retries=retries))
    w.faults.armed.add(boundary)
    with pytest.raises(SimulatedCrash):
        w.service.run(record["task_id"])
    assert w.service.cancel(record["task_id"])["cancel_requested"]  # the task is mid-run: the Stop is recorded durably, honoured at a boundary
    w.restart()
    after = w.store.record(record["task_id"])
    assert (after["state"], after["terminal_reason"]) == ("cancelled", "cancelled")  # not resumed, not failed, not completed
    assert w.service.run(record["task_id"])["state"] == "cancelled"
    assert _errors(w, record["task_id"]) == ["task_cancelled"] and _finals(w, record["task_id"]) == 0
    assert any('"event":"task.recovered"' in line and '"state_to":"cancelled"' in line for line in w.lines)


def test_an_interrupted_task_whose_deadline_passed_while_the_core_was_down_is_expired_not_failed(tmp_path):
    w = World(tmp_path, [grant("documents")])
    record, _ = w.service.submit(request(seconds=60))
    w.faults.armed.add("after:retrieved")
    with pytest.raises(SimulatedCrash):
        w.service.run(record["task_id"])
    w.clock.advance(3600)
    w.restart()
    after = w.store.record(record["task_id"])
    assert (after["state"], after["terminal_reason"]) == ("expired", "expired") and _errors(w, record["task_id"]) == ["task_expired"]


def test_a_stop_that_arrives_during_verification_is_honoured_before_the_answer_is_finished(tmp_path):
    w = World(tmp_path, [grant("documents")])
    record, _ = w.service.submit(request())
    hit = w.faults.hit

    def stop_at(name: str) -> None:
        hit(name)
        if name == "after:verified":
            w.service.cancel(record["task_id"])

    w.faults.hit = stop_at  # type: ignore[method-assign]
    final = w.service.run(record["task_id"])
    assert (final["state"], final["terminal_reason"]) == ("cancelled", "cancelled") and _finals(w, record["task_id"]) == 0


# ---- UC-002: the shape the app's TaskEnding reads as "not enough evidence" ---------------------------------------------------------------------------
def test_the_no_evidence_answer_is_the_only_partial_answer_with_no_citation_and_partial_work(tmp_path):
    w = World(tmp_path, [grant("documents")])
    w.retriever.only = set()  # the source is searched and has nothing that matches
    empty = w.run_new(request(key="idem-key-0001"))
    assert empty["state"] == "partially_completed" and all(
        call.passages == () for call in w.model.calls
    )  # it may answer from what it knows, never as a found fact
    for answer in (w.service.answer(empty["task_id"]), w.service.answer_v11(empty["task_id"])):
        assert answer["citations"] == [] and "partial_work" in answer["limitations"]
    w.retriever.only = None
    w.model.mode = "extra_figure"  # a real citation does not support a separate invented figure
    partial = w.run_new(request(key="idem-key-0002"))
    assert partial["state"] == "partially_completed"
    answer = w.service.answer(partial["task_id"])
    assert answer["citations"] and "figures_unproven" in answer["limitations"]
    assert answer["verification"]["status"] == "partially_verified"
