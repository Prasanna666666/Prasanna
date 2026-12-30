"""UC-033: the owner's computer and a paired device share one durable task and conversation: progress and results, stop and resume, the exact
approval workflow, explicit reconnecting and disconnected states, and no consequential action run twice. Real Core, relay-free signed calls,
synthetic clients and data."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web as chat_web
import atlas_client
import atlas_core_link
from test_agent_run import GOALS, AgentWorld, ask, records, states

from atlas_core.contracts import validate

CONTROL = "/v1/handoffs/control"
DEVICE = "phone-device-0001"


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    yield w
    w.close()


def held_run(world, key="boiler"):
    """An agent run on the owner's computer whose invitation waits for approval."""
    core = world.open()
    core.api._check = True  # every reply is checked against the 1.1 contract
    question, plan, answer, quote = GOALS[key]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    core.service.run(task_id)
    return core, link, task_id


def share(world, task_id, **extra):
    return world.client().post_json("/v1/handoffs/share", {"task_id": task_id, "device_id": DEVICE} | extra)


def control(client, task_id, operation, **extra):
    value = client.post_json(CONTROL, {"task_id": task_id, "operation": operation} | extra)
    validate("HandoffControlResult", value, "1.1")
    return value


def refused(client, task_id, operation, **extra) -> str:
    with pytest.raises(atlas_client.ClientError) as caught:
        client.post_json(CONTROL, {"task_id": task_id, "operation": operation} | extra)
    return caught.value.code


def held(value):
    return next(step["approval_id"] for step in value["steps"] if step["state"] == "held")


def test_a_read_only_share_gives_no_control_and_control_is_off_unless_asked(world):
    _core, _, task_id = held_run(world)
    device = world.device()
    assert refused(device, task_id, "status") == "not_found"
    share(world, task_id)
    assert "control" not in device.get("/v1/handoffs")["handoffs"][0]
    assert refused(device, task_id, "status") == "not_found" and world.sent == []


def test_the_device_reads_progress_reviews_the_exact_payload_and_approves_once(world):
    _core, link, task_id = held_run(world)
    share(world, task_id, control=True)
    device = world.device()
    assert device.get("/v1/handoffs")["handoffs"][0]["control"] is True
    status = control(device, task_id, "status")
    assert [step["state"] for step in status["steps"]] == ["done", "done", "held"] and status["state"] == "partially_completed"
    review = control(device, task_id, "review", approval_id=held(status))
    assert review["review"]["outcome"]["exact_payload"] == {"to": "sam@example.invalid", "event": f"agent-{task_id}-1"}
    assert world.sent == []
    assert refused(device, task_id, "approve", approval_id=held(status), digest="0" * 64) == "conflict" and world.sent == []
    approval = held(status)
    done = control(device, task_id, "approve", approval_id=approval, digest=review["digest"])
    assert done["granted"] and done["outcome"]["status"] == "done" and world.sent == [review["review"]["outcome"]["exact_payload"]]
    assert states(link, task_id)[2] == ("calendar.send_invitation", "done")  # the computer sees the same task and result
    # a reconnecting device repeating the call, and the computer approving the same step, run nothing again
    assert refused(device, task_id, "approve", approval_id=approval, digest=review["digest"]) == "not_found"
    assert link.decide_pending(approval, review["digest"], approve=True) is None
    assert len(world.sent) == 1


def test_the_device_declines_a_held_step(world):
    _core, link, task_id = held_run(world)
    share(world, task_id, control=True)
    device = world.device()
    approval = held(control(device, task_id, "status"))
    digest = control(device, task_id, "review", approval_id=approval)["digest"]
    assert control(device, task_id, "decline", approval_id=approval, digest=digest)["declined"]
    assert states(link, task_id)[2] == ("calendar.send_invitation", "declined") and world.sent == []


def test_control_reaches_only_the_shared_task_and_ends_when_revoked(world):
    _core, link, task_id = held_run(world)
    other = chat_web.start(link, GOALS["rent"][0], agent=True)
    share(world, task_id, control=True)
    device = world.device()
    approval = held(control(device, task_id, "status"))
    assert refused(device, other, "status") == "not_found"
    assert refused(device, task_id, "review", approval_id="0" * 16) == "not_found"
    for path in ("/v1/actions/approve", "/v1/actions/pending/review"):  # the owner routes stay owner only
        with pytest.raises(atlas_client.ClientError) as caught:
            device.post_json(path, {"approval_id": approval})
        assert caught.value.code == "forbidden"
    world.client().post_json("/v1/handoffs/revoke", {"task_id": task_id})
    assert refused(device, task_id, "review", approval_id=approval) == "not_found" and world.sent == []


def test_the_device_pauses_resumes_and_stops_the_shared_run(world):
    core = world.open()
    core.api._check = True
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    share(world, task_id, control=True)
    device = world.device()
    assert control(device, task_id, "pause")["paused"] is True
    assert core.service.run(task_id)["state"] == "queued" and records(core, "notes") == []
    assert control(device, task_id, "resume")["paused"] is False
    core.service.run(task_id)
    assert records(core, "notes") == ["Pay rent"] and control(device, task_id, "status")["state"] == "completed"
    second = chat_web.start(link, GOALS["boiler"][0], agent=True)
    share(world, second, control=True)
    assert control(device, second, "stop")["state"] == "cancelled" and records(core, "calendar") == []


def question_for(task_scope, follow, key):
    return {
        "objective": "And when is it due",
        "source_scope": task_scope,
        "budget": {"max_seconds": 120, "max_retries": 1},
        "idempotency_key": key,
        "follow_up_of": follow,
    }


def test_the_conversation_continues_across_both_clients(world):
    core, _link, task_id = held_run(world)
    device, owner = world.device(), world.client()
    scope = owner.get(f"/v1/tasks/{task_id}")["source_scope"]
    share(world, task_id)
    with pytest.raises(atlas_client.ClientError):  # reading is not continuing
        device.post_json("/v1/tasks", question_for(scope, task_id, "device-follow-0001"))
    share(world, task_id, control=True)
    mine = device.post_json("/v1/tasks", question_for(scope, task_id, "device-follow-0002"))
    theirs = owner.post_json("/v1/tasks", question_for(scope, mine["task_id"], "owner-follow-00001"))
    conversation = {owner.get(f"/v1/tasks/{i}").get("conversation_id") for i in (mine["task_id"], theirs["task_id"])}
    assert conversation == {task_id}
    turns = core.service._earlier_turns(mine["task_id"], core.service._d.policy.decide(scope, world.clock())[1])
    assert [turn[0] for turn in turns] == [task_id]
    later = core.service._earlier_turns(theirs["task_id"], core.service._d.policy.decide(scope, world.clock())[1])
    assert [turn[0] for turn in later] == [task_id, mine["task_id"]]


class Flaky:
    def __init__(self, real) -> None:
        self.real, self.down = real, False

    def __getattr__(self, name):
        call = getattr(self.real, name)

        def wrapped(*args, **kwargs):
            if self.down:
                raise atlas_client.ClientError("connection", "down")
            return call(*args, **kwargs)

        return wrapped


def test_a_lost_core_is_shown_as_reconnecting_then_disconnected_and_recovers(world):
    _core, _, task_id = held_run(world)
    client = Flaky(world.client())
    link = atlas_core_link.CoreLink(client)
    assert link.connection == "disconnected"  # nothing has been verified yet
    assert link.task(task_id, "") is not None and link.connection == "connected"
    client.down = True
    shown = chat_web.block(link, task_id, page="/home")
    assert link.connection == "reconnecting" and "Reconnecting to the Core" in shown and "http-equiv" not in shown and "<a href='/home'>Refresh</a>" in shown
    assert "180.00" not in shown  # nothing stale is shown as current
    for _ in range(atlas_core_link.RECONNECT_TRIES):
        shown = chat_web.block(link, task_id, page="/home")
    assert link.connection == "disconnected" and "Disconnected from the Core" in shown and "http-equiv='refresh'" not in shown
    client.down = False
    assert "180.00" in chat_web.block(link, task_id, page="/home") and link.connection == "connected"
    assert world.sent == []


def test_the_native_clients_name_the_control_route_and_reconnecting_state():
    """Swift is not compiled here; the sources are checked for the control operations and the explicit states."""
    native = Path(__file__).resolve().parents[2] / "native"
    client = (native / "shared" / "AtlasCoreShared" / "Sources" / "AtlasMacClient" / "CoreClient.swift").read_text()
    state = (native / "ios" / "Sources" / "MobileState.swift").read_text()
    views = (native / "ios" / "Sources" / "RemoteViews.swift").read_text()
    assert '"/v1/handoffs/control"' in client and "control: Bool" in client
    assert "case unavailable, checking, authorized, reconnecting, failed(String)" in state and "controlShared" in state
    assert "followUpOf: sharedFollowUp ?? prior" in state and "state.continueShared(taskID)" in views
    assert "public let state: String?" in (native / "shared" / "AtlasCoreShared" / "Sources" / "AtlasMacClient" / "Contracts.swift").read_text()
    assert (
        "device.connection" in (native / "macos" / "Sources" / "AtlasMacUI" / "SettingsScreen.swift").read_text()
    )  # the connection state moved to Settings with the Mac redesign (NA-46)
    assert all(f'"{operation}"' in views for operation in ("review", "approve", "decline", "pause", "resume", "stop"))
