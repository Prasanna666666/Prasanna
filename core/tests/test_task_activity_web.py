"""UC-012 ordinary Activity long-task view and stop over real typed task records."""

from __future__ import annotations

from copy import deepcopy

import pytest
from atlas_task_activity_web import DISPLAY_LIMIT, PENDING_PATH, STOP_PATH, panel, stop

TASK = "task-running-0001"
DATE = "2026-12-25T10:00:00+00:00"
DUE = "2026-12-25T10:10:00+00:00"


def record(state="running", checkpoint="retrieved", cancel=False, task=TASK):
    return {
        "task_id": task,
        "state": state,
        "created_at": DATE,
        "updated_at": DATE,
        "deadline": DUE,
        "attempt": 1,
        "budget": {"max_retries": 2, "max_seconds": 600},
        "checkpoint_step": checkpoint,
        "cancel_requested": cancel,
        "idempotency_key": "idempotency0001",
    }


def receipt(state="completed"):
    return {
        "task_id": TASK,
        "terminal_state": state,
        "idempotency_key": "idempotency0001",
        "audit_ref": "audit0001",
        "started_at": DATE,
        "finished_at": DUE,
    }


class Reader:
    def __init__(self, value=None, final=None):
        self.value = record() if value is None else value
        self.final = final
        self.calls = []
        self.pending = {"items": [{"task_id": TASK, "question": "Compare documents"}], "more": False}

    def task(self, task_id, part):
        self.calls.append(("GET", task_id, part))
        return deepcopy(self.final if part == "receipt" else self.value)

    def post(self, path, body):
        self.calls.append(("POST", path, body))
        if path == PENDING_PATH:
            return deepcopy(self.pending)
        if path == f"/v1/tasks/{TASK}/cancel":
            self.value["cancel_requested"] = True
            return deepcopy(self.value)
        return None


def test_pending_task_acknowledgement_progress_and_eta_unavailable():
    link = Reader()
    html = panel(link)
    assert "Compare documents" in html
    assert "Received: 2026-12-25" in html and "Last recorded update" in html
    assert "Retrieval</strong> · Recorded complete" in html
    assert "Draft</strong> · Not recorded complete" in html
    assert "Retries recorded: 1 of 2" in html
    assert "ETA unavailable" in html and "not an arrival estimate" in html
    assert "Stop task" in html and STOP_PATH in html
    assert "Final receipt" not in html
    assert link.calls == [("POST", PENDING_PATH, {"query": "", "view": "pending"}), ("GET", TASK, "")]


def test_owner_stop_is_explicit_idempotent_and_does_not_claim_completed():
    link = Reader()
    assert stop(link, TASK).startswith("Stop requested")
    assert stop(link, TASK).startswith("Stop was already requested")
    assert sum(call[0] == "POST" for call in link.calls) == 1
    html = panel(link, TASK)
    assert "Stop requested" in html and "Stop task" not in html
    assert "Completed</strong>" not in html
    link.value = record("cancelled", cancel=True)
    link.final = receipt("cancelled")
    html = panel(link, TASK)
    assert "The Core confirms this task stopped" in html and "Final receipt" in html
    assert "audit0001" in html and "Finished" in html
    assert "already ended" in stop(link, TASK)


@pytest.mark.parametrize("state", ["completed", "partially_completed", "failed", "expired"])
def test_terminal_state_reports_exact_receipt_and_available_result_link(state):
    link = Reader(record(state), receipt(state))
    html = panel(link, TASK)
    assert "Final receipt" in html and "audit0001" in html
    assert "Open result or reason" in html and f"/home?task={TASK}" in html
    assert "Stop task" not in html and "ETA unavailable" not in html
    if state == "partially_completed":
        assert "Do not treat the result as complete" in html


def test_mismatched_receipt_is_not_claimed_and_unavailable_read_is_honest():
    link = Reader(record("completed"), receipt("failed"))
    assert "Final receipt unavailable" in panel(link, TASK)
    assert "audit0001" not in panel(link, TASK)
    assert "Task status unavailable" in panel(Reader(record(task="other-task-0001")), TASK)
    assert "Core is not connected" in panel(None)
    link.pending = None
    assert "state is unavailable" in panel(link)


def test_unknown_checkpoint_does_not_guess_progress():
    html = panel(Reader(record(checkpoint="unknown")), TASK)
    assert "Progress is unavailable" in html
    assert "Recorded complete" not in html


def test_pending_view_is_bounded_and_no_hidden_claim_of_complete_listing():
    class MatchingReader(Reader):
        def task(self, task_id, part):
            self.value["task_id"] = task_id
            return super().task(task_id, part)

    link = MatchingReader()
    link.pending = {"items": [{"task_id": f"task-number-{n:04d}", "question": f"Task {n}"} for n in range(20)], "more": True}
    html = panel(link)
    assert "more are not shown here" in html
    assert sum(call[0] == "GET" for call in link.calls) == DISPLAY_LIMIT


def test_task_title_and_notice_are_escaped_and_bad_task_id_does_not_send():
    link = Reader()
    link.pending["items"][0]["question"] = "<b>Private task</b>"
    html = panel(link, notice="<b>Notice</b>")
    assert "<b>Private task</b>" not in html and "&lt;b&gt;Private task&lt;/b&gt;" in html
    assert "<b>Notice</b>" not in html
    before = len(link.calls)
    assert "Stop not requested" in stop(link, "bad/path")
    assert len(link.calls) == before


def test_real_signed_task_records_show_independent_work_and_persistent_receipt(tmp_path):
    """The ordinary owner API has two independent tasks; refresh, stop and restart never create duplicates."""
    from conftest import World, grant, request
    from test_api import Harness

    world = World(tmp_path, [grant("documents")])

    class SignedReader:
        def __init__(self):
            self.h = Harness(world)

        def task(self, task_id, part):
            path = f"/v1/tasks/{task_id}" + (f"/{part}" if part else "")
            status, body = self.h.json("GET", path, version="1.1")
            return body if status == 200 else None

        def post(self, path, body):
            status, got = self.h.json("POST", path, body, version="1.1")
            return got if status in (200, 201) else None

    link = SignedReader()
    first = link.post("/v1/tasks", request(key="task-progress-first", objective="Review the appliance document"))
    second = link.post("/v1/tasks", request(key="task-progress-second", objective="Compare its delivery cost"))
    a, b = first["task_id"], second["task_id"]
    assert a != b
    html = panel(link)
    assert "Review the appliance document" in html and "Compare its delivery cost" in html
    assert html.count("Waiting to run") == 2 and "ETA unavailable" in html
    before = len(world.retriever.calls)
    panel(link)
    assert len(world.retriever.calls) == before
    world.service.run(b)
    done = panel(link, b)
    assert "Completed" in done and "Final receipt" in done
    assert "Waiting to run" in panel(link, a)
    assert "task stopped" in stop(link, a)
    stopped = panel(link, a)
    assert "Stopped" in stopped and "Final receipt" in stopped
    world.restart()
    restarted = SignedReader()
    assert "Final receipt" in panel(restarted, a) and "Final receipt" in panel(restarted, b)
    assert "No pending Core conversation tasks" in panel(restarted)


def test_running_checkpoint_does_not_block_independent_foreground_acknowledgement(tmp_path):
    """Keep the synthetic local model busy; the owner can still inspect/submit another task."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from conftest import World, grant, request
    from test_api import Harness

    world = World(tmp_path, [grant("documents")])
    reached, release = Event(), Event()

    def hold():
        if not world.model.calls[-1].passages:
            return  # the planning call reads nothing and comes before retrieval; the model is held while it drafts
        reached.set()
        if not release.wait(5):
            raise RuntimeError("test model was not released")

    world.model.on_call = hold
    first = Harness(world)
    _, task = first.json("POST", "/v1/tasks", request(key="task-progress-running"), version="1.1")
    task_id = task["task_id"]

    class SignedReader:
        def __init__(self):
            self.h = Harness(world)

        def task(self, task_id, part):
            status, body = self.h.json("GET", f"/v1/tasks/{task_id}" + (f"/{part}" if part else ""), version="1.1")
            return body if status == 200 else None

        def post(self, path, body):
            status, got = self.h.json("POST", path, body, version="1.1")
            return got if status in (200, 201) else None

    with ThreadPoolExecutor(max_workers=2) as workers:
        running = workers.submit(world.service.run, task_id)
        try:
            assert reached.wait(3)
            link = SignedReader()
            assert "Retrieval</strong> · Recorded complete" in panel(link, task_id)
            assert "Draft</strong> · Not recorded complete" in panel(link, task_id)
            foreground = workers.submit(link.post, "/v1/tasks", request(key="task-progress-other"))
            other = foreground.result(timeout=2)
            assert other["task_id"] != task_id and other["state"] == "queued"
            assert not release.is_set() and not running.done()
            assert "Waiting to run" in panel(link, other["task_id"])
        finally:
            release.set()
        assert running.result(timeout=4)["state"] == "completed"
    assert "Final receipt" in panel(SignedReader(), task_id)


def test_pending_conversation_scope_and_unavailable_read_stops_further_checks():
    link = Reader()
    link.value = None
    link.pending = {
        "items": [{"task_id": f"task-number-{n:04d}", "question": f"Task {n}"} for n in range(3)],
        "more": False,
    }
    html = panel(link)
    assert "Conversation tasks" in html and "Temporary conversations and other background jobs are not listed" in html
    assert "Task status unavailable" in html and "Further task checks paused" in html
    assert "Showing 1 task record" in html
    assert sum(call[0] == "GET" for call in link.calls) == 1


def test_interrupted_task_resumes_once_on_activity_after_restart(tmp_path):
    """A crash after the verified checkpoint resumes from that checkpoint on the Activity page: one record, one final event, one receipt."""
    from conftest import World, grant, request
    from test_api import Harness

    from atlas_core.service import SimulatedCrash

    world = World(tmp_path, [grant("documents")])
    _, task = Harness(world).json("POST", "/v1/tasks", request(key="task-resume-once", objective="Resume the appliance question"), version="1.1")
    task_id = task["task_id"]
    world.faults.armed.add("after:verified")
    with pytest.raises(SimulatedCrash):
        world.service.run(task_id)
    world.restart()

    class SignedReader:
        def __init__(self):
            self.h = Harness(world)

        def task(self, task_id, part):
            status, body = self.h.json("GET", f"/v1/tasks/{task_id}" + (f"/{part}" if part else ""), version="1.1")
            return body if status == 200 else None

        def post(self, path, body):
            status, got = self.h.json("POST", path, body, version="1.1")
            return got if status in (200, 201) else None

    resumed = panel(SignedReader(), task_id)
    assert "Waiting to run" in resumed and "Retrieval</strong> · Recorded complete" in resumed
    assert "Resume the appliance question" in panel(SignedReader())
    assert world.service.recover() == []  # a second start-up does not queue the same task again
    assert world.service.run(task_id)["state"] == "completed"
    done = panel(SignedReader(), task_id)
    assert "Final receipt" in done and "Completed" in done
    assert [e["type"] for e in world.store.events_after(task_id, 0)].count("final") == 1
    world.restart()
    assert "No pending Core conversation tasks" in panel(SignedReader())
    assert "Final receipt" in panel(SignedReader(), task_id)
