"""UC-062: a chosen-editor task in the owner's bounded desktop session. SYNTHETIC driver, window list and planner: no real app or permission."""

from __future__ import annotations

import json

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.desktop_actions import register_desktop_actions
from atlas_core.desktop_bridge import DesktopError, DesktopSession
from atlas_core.desktop_task import DesktopTask

WINDOWS = [{"app": "TextEdit", "title": "Draft"}, {"app": "Mail", "title": "Inbox"}]
PLAN = {"steps": [{"action": "type", "text": "Shopping: milk, eggs"}, {"action": "click", "button": "Save"}]}


class Editor:
    """A synthetic editor: the typed text and the saved copy are its local result."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.text, self.saved, self.failure = "", "", None

    def type(self, app, window, text):
        if self.failure:
            raise DesktopError(self.failure)
        self.calls.append(("type", app, window))
        self.text += text

    def click(self, app, window, button):
        self.calls.append(("click", app, window, button))
        if button == "Save":
            self.saved = self.text


class World:
    def __init__(self, plan=PLAN, app="TextEdit", window="Draft", ttl=300, enable=True):
        self.editor, self.now, self.windows, self.prompts = Editor(), 0.0, list(WINDOWS), []
        self.listing_error = None
        self.session = DesktopSession(self.lister, clock=lambda: self.now)
        if enable:
            self.session.enable([{"app": app, "window": window}], ttl=ttl)
        self.gateway = ActionGateway()
        register_desktop_actions(self.gateway, self.editor, lister=self.lister, session=self.session)

        def planner(prompt):
            self.prompts.append(prompt)
            return plan if isinstance(plan, str) else json.dumps(plan)

        self.task = DesktopTask(
            "Write my shopping list and save it", app, window, planner=planner, gateway=self.gateway, session=self.session, lister=self.lister
        )

    def lister(self):
        if self.listing_error:
            raise DesktopError(self.listing_error)
        return self.windows

    def approve(self, out):
        approval = out["pending"]["approval_id"]
        assert self.gateway.grant(approval, by_owner=True)
        return self.task.run(approval)


def test_an_editor_task_runs_step_by_step_with_exact_approval_and_ends_the_session():
    world = World()
    out = world.task.run()
    assert out["state"] == "needs_approval" and out["session"]["state"] == "on" and world.editor.calls == []
    assert out["pending"]["payload"] == {"app": "TextEdit", "window": "Draft", "text": "Shopping: milk, eggs"}
    out = world.approve(out)
    assert out["state"] == "needs_approval" and [p["outcome"] for p in out["progress"]] == ["done"]
    assert out["pending"]["payload"] == {"app": "TextEdit", "window": "Draft", "button": "Save"}
    out = world.approve(out)
    assert out["state"] == "completed" and out["session"]["state"] == "off"
    assert world.editor.saved == "Shopping: milk, eggs"
    assert [s["outcome"] for s in out["session"]["steps"]] == ["done", "done"] and len(out["progress"]) == 2
    assert world.task.run()["state"] == "completed" and len(world.editor.calls) == 2


def test_nothing_runs_without_a_granted_approval():
    world = World()
    first = world.task.run()
    assert world.task.run()["pending"] == first["pending"]
    again = world.task.run(first["pending"]["approval_id"])  # never granted
    assert again["state"] == "needs_approval" and world.editor.calls == []


def test_stop_ends_the_session_and_withdraws_the_waiting_approval():
    world = World()
    approval = world.task.run()["pending"]["approval_id"]
    world.task.stop()
    assert world.gateway.grant(approval, by_owner=True) is False
    out = world.task.run(approval)
    assert out["state"] == "stopped" and out["session"]["state"] == "off" and world.editor.calls == []


def test_the_owner_takes_over_and_hands_back_with_a_fresh_approval():
    world = World()
    approval = world.task.run()["pending"]["approval_id"]
    world.task.take_over()
    out = world.task.run(approval)
    assert out["state"] == "owner_control" and out["session"]["state"] == "paused" and world.editor.calls == []
    world.task.hand_back()
    fresh = world.task.run()
    assert fresh["pending"]["approval_id"] != approval
    assert world.approve(fresh)["progress"][0]["outcome"] == "done"


@pytest.mark.parametrize(("control", "state"), [("stop", "stopped"), ("take_over", "owner_control")])
def test_stop_or_take_over_during_a_step_keeps_the_later_steps_from_running(control, state):
    world = World()
    typed = world.editor.type

    def type_then_interrupt(app, window, text):
        typed(app, window, text)
        getattr(world.task, control)()

    world.editor.type = type_then_interrupt
    out = world.approve(world.task.run())
    assert out["state"] == state and out["pending"] is None
    assert [c[0] for c in world.editor.calls] == ["type"] and world.editor.saved == ""


def test_pausing_or_stopping_the_session_itself_is_honoured():
    world = World()
    world.task.run()
    world.session.pause()
    assert world.task.status()["state"] == "owner_control"
    world.session.stop()
    assert world.task.status()["state"] == "stopped"


def test_the_session_time_limit_ends_the_task():
    world = World(ttl=10)
    approval = world.task.run()["pending"]["approval_id"]
    world.gateway.grant(approval, by_owner=True)
    world.now = 11
    out = world.task.run(approval)
    assert (out["state"], out["code"]) == ("expired", "session_expired") and world.editor.calls == []


@pytest.mark.parametrize("code", ["permission_needed", "not_on_a_mac"])
def test_a_missing_permission_when_listing_windows_is_reported_and_nothing_is_planned(code):
    world = World()
    world.listing_error = code
    out = world.task.run()
    assert (out["state"], out["code"]) == ("unavailable", code) and world.prompts == [] and out["session"]["state"] == "off"


def test_a_missing_permission_when_typing_is_reported_and_ends_the_session():
    world = World()
    world.editor.failure = "permission_needed"
    out = world.approve(world.task.run())
    assert (out["state"], out["code"]) == ("unavailable", "permission_needed") and out["session"]["state"] == "off"


def test_no_session_an_unsupported_app_or_a_closed_window_never_reaches_the_planner():
    for world, expected in (
        (World(enable=False), ("unavailable", "no_desktop_session")),
        (World(app="Mail", window="Inbox"), ("failed", "app_not_supported")),
        (World(window="Gone"), ("unavailable", "window_not_open")),
    ):
        out = world.task.run()
        assert (out["state"], out["code"]) == expected and world.prompts == [] and world.editor.calls == []


@pytest.mark.parametrize(
    "plan",
    [
        "not json",
        {"steps": []},
        {"steps": [{"action": "type", "text": "x", "app": "Mail"}]},
        {"steps": [{"action": "click", "button": "Send", "window": "Inbox"}]},
        {"steps": [{"action": "screenshot"}]},
        {"steps": [{"action": "type", "text": "x" * 501}]},
    ],
)
def test_a_plan_cannot_reach_another_app_or_do_anything_else(plan):
    world = World(plan=plan)
    out = world.task.run()
    assert (out["state"], out["code"]) == ("failed", "bad_plan") and world.editor.calls == [] and out["session"]["state"] == "off"
