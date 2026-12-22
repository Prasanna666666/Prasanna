"""Apple Reminders and Notes: create and edit through the Action Gateway, reversible, and never prompting (PRD 4.4). Fake driver only;
the Mac driver runs fixed osascript and is refused off macOS. Synthetic data only."""

from __future__ import annotations

import pytest

from atlas_core.actions import ActionGateway, ActionNotPerformed
from atlas_core.apple_actions import MacDriver, register_apple_actions


class FakeApple:
    def __init__(self) -> None:
        self.reminders: dict[str, dict] = {}
        self.notes: dict[str, dict] = {}
        self.counter = 0

    def _new(self) -> str:
        self.counter += 1
        return f"id-{self.counter}"

    def reminder_create(self, list_name, title, notes):
        item = self._new()
        self.reminders[item] = {"list": list_name, "title": title, "notes": notes, "done": False}
        return item

    def reminder_set_done(self, item_id, done):
        prior = self.reminders[item_id]["done"]
        self.reminders[item_id]["done"] = done
        return prior

    def reminder_delete(self, item_id):
        del self.reminders[item_id]

    def note_create(self, folder, title, body):
        item = self._new()
        self.notes[item] = {"folder": folder, "title": title, "body": body}
        return item

    def note_body(self, item_id):
        return self.notes[item_id]["body"]

    def note_set_body(self, item_id, body):
        self.notes[item_id]["body"] = body

    def note_delete(self, item_id):
        del self.notes[item_id]


@pytest.fixture
def world():
    apple = FakeApple()
    gateway = ActionGateway()
    register_apple_actions(gateway, apple)
    return gateway, apple


def run(gateway, name, payload, key):
    return gateway.propose(name, payload, origin="owner_request", idempotency_key=key)


def test_creating_a_reminder_runs_without_an_approval_prompt_and_can_be_undone(world):
    gateway, apple = world
    done = run(gateway, "apple_reminders.create", {"title": "Renew passport", "list": "Home"}, "r1")
    assert done.status == "done", done
    item = done.result["id"]
    assert apple.reminders[item]["title"] == "Renew passport"
    undone = gateway.undo(done.action_id)
    assert undone.status in {"undone", "done"} and item not in apple.reminders


def test_completing_a_reminder_records_the_prior_state_and_undo_restores_it(world):
    gateway, apple = world
    item = run(gateway, "apple_reminders.create", {"title": "Pay boiler"}, "r1").result["id"]
    done = run(gateway, "apple_reminders.complete", {"id": item, "done": True}, "r2")
    assert done.status == "done" and apple.reminders[item]["done"] is True
    gateway.undo(done.action_id)
    assert apple.reminders[item]["done"] is False


def test_a_note_is_created_and_an_append_keeps_the_earlier_text_for_undo(world):
    gateway, apple = world
    made = run(gateway, "apple_notes.create", {"title": "Trip ideas", "body": "Lisbon in May.", "folder": "Travel"}, "n1")
    item = made.result["id"]
    assert apple.notes[item]["folder"] == "Travel"
    added = run(gateway, "apple_notes.append", {"id": item, "text": "Check the tram pass."}, "n2")
    assert apple.notes[item]["body"] == "Lisbon in May.\nCheck the tram pass."
    gateway.undo(added.action_id)
    assert apple.notes[item]["body"] == "Lisbon in May."


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("apple_reminders.create", {"title": "  "}),
        ("apple_reminders.create", {"title": "x" * 201}),
        ("apple_reminders.complete", {"id": "id-1", "done": "yes"}),
        ("apple_notes.create", {"title": "t", "body": 5}),
        ("apple_notes.append", {"id": "id-1", "text": "a\x00b"}),
    ],
)
def test_a_malformed_value_is_refused_and_nothing_is_changed(world, name, payload):
    gateway, apple = world
    outcome = run(gateway, name, payload, "bad")
    assert outcome.status != "done"
    assert apple.reminders == {} and apple.notes == {}


def test_deletion_is_not_offered(world):
    gateway, _ = world
    assert run(gateway, "reminders.delete", {"id": "id-1"}, "d1").status == "refused"


def test_the_mac_driver_refuses_off_macos(monkeypatch):
    monkeypatch.setattr("atlas_core.apple_actions.sys.platform", "linux")
    with pytest.raises(ActionNotPerformed) as refused:
        MacDriver().note_create("Notes", "t", "b")
    assert refused.value.args[0] == "not_macos"


def test_the_core_registers_the_apple_actions_only_with_a_driver_and_runs_them_through_the_actions_route(tmp_path):  # APL-01, app level
    from test_first_use_workflow import _api
    from test_operations_api import OpsWorld

    apple = FakeApple()
    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    world = OpsWorld(tmp_path / "with", apple_driver=apple)
    core = world.build()
    try:
        names = {spec.name for spec in core.action_gateway.specs()}
        assert {"apple_reminders.create", "apple_reminders.complete", "apple_notes.create", "apple_notes.append"} <= names
        call = _api(world, core)
        done = call(
            "POST",
            "/v1/actions",
            {"action": "apple_reminders.create", "payload": {"title": "Renew passport", "list": "Home"}, "idempotency_key": "apple-core-1"},
        )
        assert done["status"] == "done" and not done.get("approval_id")  # no approval prompt (PRD 4.4)
        (item,) = apple.reminders
        assert apple.reminders[item]["title"] == "Renew passport"
        assert core.action_gateway.undo(done["action_id"]).status in {"undone", "done"} and apple.reminders == {}
    finally:
        world.close()
    plain = OpsWorld(tmp_path / "without")
    core = plain.build()
    try:
        assert not {spec.name for spec in core.action_gateway.specs()} & {"apple_reminders.create", "apple_notes.create"}
    finally:
        plain.close()
