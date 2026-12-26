"""UC-030: a planned multi-step task is previewed, then run only as previewed, through the Action Gateway as the owner's own request."""

from datetime import UTC, datetime

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.action_plan import MAX_STEPS, check_plan, plan_id
from atlas_core.errors import CoreError

PREVIEW = "/v1/actions/plan/preview"
RUN = "/v1/actions/plan/run"


def event(identity):
    return {
        "id": identity,
        "title": "Planned " + identity,
        "date": "2026-12-22T09:00:00+00:00",
        "fields": {"starts": "2026-12-22T09:00:00+00:00", "ends": "2026-12-22T10:00:00+00:00"},
    }


def note(identity):
    return {"id": identity, "title": "Note " + identity, "date": "2026-12-22T09:00:00+00:00", "fields": {"text": "Synthetic note."}}


def steps():
    return [{"action": "calendar.create", "payload": event("plan-e1")}, {"action": "notes.create", "payload": note("plan-n1")}]


def changed_steps():
    return [steps()[0], {"action": "notes.create", "payload": note("plan-n2")}]


@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 20, 9, tzinfo=UTC)
    yield w
    w.close()


def test_a_plan_is_previewed_with_each_steps_effects_and_nothing_runs(world):
    core = world.build()
    call = _api(world, core)
    assert call("POST", PREVIEW, {"steps": steps()}, status=401, signed=False)["code"] == "unauthenticated"
    preview = call("POST", PREVIEW, {"steps": steps()})
    assert preview["count"] == 2 and [row["action"] for row in preview["steps"]] == ["calendar.create", "notes.create"]
    assert all("local_reversible" in row["effects"] for row in preview["steps"])
    assert not core.edits.in_domain("calendar") and not core.edits.in_domain("notes")


def test_a_run_of_the_previewed_steps_completes_and_a_changed_step_is_refused(world):
    core = world.build()
    call = _api(world, core)
    preview = call("POST", PREVIEW, {"steps": steps()})
    changed = changed_steps()
    assert call("POST", RUN, {"steps": changed, "plan_id": preview["plan_id"]}, status=400)["code"] == "invalid_request"
    assert not core.edits.in_domain("notes")
    result = call("POST", RUN, {"steps": steps(), "plan_id": preview["plan_id"]})
    assert result["status"] == "completed" and result["detail"] == "" and len(result["completed"]) == 2
    assert [x.record.title for x in core.edits.in_domain("calendar")] == ["Planned plan-e1"]
    assert [x.record.title for x in core.edits.in_domain("notes")] == ["Note plan-n1"]


def test_unregistered_actions_and_bad_shapes_are_refused_before_anything_runs(world):
    core = world.build()
    call = _api(world, core)
    actions = {spec.name: spec for spec in core.action_gateway.specs()}
    for bad in (
        [{"action": "shell.run", "payload": {}}],
        [{"action": "calendar.create", "payload": "not an object"}],
        [{"action": "calendar.create", "payload": {}, "extra": 1}],
        [],
        [{"action": "calendar.create", "payload": {"blob": "x" * 5000}}],
        [{"action": "notes.create", "payload": note(str(i))} for i in range(MAX_STEPS + 1)],
    ):
        assert call("POST", PREVIEW, {"steps": bad}, status=400)["code"] == "invalid_request"
    with pytest.raises(CoreError):
        check_plan([{"action": "shell.run", "payload": {}}], actions)
    assert plan_id(check_plan(steps(), actions)) == plan_id(check_plan(steps(), actions))
    assert plan_id(check_plan(steps(), actions)) != plan_id(check_plan(changed_steps(), actions))
    assert not core.edits.in_domain("calendar")


def test_a_step_that_needs_approval_stops_the_plan_and_hands_back_the_approval(world):
    core = world.build()
    call = _api(world, core)
    invite = {"to": "alex@example.invalid", "event": "plan-e1"}
    plan = [
        {"action": "notes.create", "payload": note("plan-n3")},
        {"action": "calendar.send_invitation", "payload": invite},
        {"action": "notes.create", "payload": note("plan-n4")},
    ]
    preview = call("POST", PREVIEW, {"steps": plan})
    assert preview["steps"][1]["effects"] == ["external_send"]
    result = call("POST", RUN, {"steps": plan, "plan_id": preview["plan_id"]})
    assert result["status"] == "needs_approval" and result["detail"] == "approval_required"
    assert result["completed"] == ["notes.create"] and result["approval"]["step_index"] == 1
    assert world.sent == [] and [x.record.title for x in core.edits.in_domain("notes")] == ["Note plan-n3"]
    granted = call("POST", "/v1/actions/approve", {"approval_id": result["approval"]["approval_id"]})
    assert granted["granted"] is True
    resumed = call(
        "POST", RUN, {"steps": plan, "plan_id": preview["plan_id"], "approvals": [{"step_index": 1, "approval_id": result["approval"]["approval_id"]}]}
    )
    assert resumed["status"] == "completed" and world.sent == [invite]
    assert (
        call("POST", RUN, {"steps": plan, "plan_id": preview["plan_id"], "approvals": [{"step_index": 1, "approval_id": result["approval"]["approval_id"]}]})[
            "status"
        ]
        == "completed"
    )
    assert world.sent == [invite]  # the same approval is single-use, and a finished step is not sent again
