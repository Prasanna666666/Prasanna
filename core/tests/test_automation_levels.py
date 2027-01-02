"""PRD-4-13: automation levels narrow what runs; every step still goes through the gateway's audit, approval and undo."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from atlas_core.actions import ActionGateway, ActionSpec
from atlas_core.automation_levels import LEVELS, act, delegate

T0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture
def world():
    state = {"notes": [], "sent": [], "now": T0}
    gateway = ActionGateway(clock=lambda: state["now"])
    gateway.configure_reversible_policy(lambda: True, lambda allowed: None)

    def add(payload):
        state["notes"].append(payload["text"])
        return {"index": len(state["notes"]) - 1}

    def undo_add(payload, result):
        state["notes"].pop(result["index"])

    def send(payload):
        state["sent"].append(payload["to"])
        return {"sent": True}

    def fail(payload):
        raise RuntimeError("provider down")

    gateway.register(ActionSpec("note.read", frozenset({"read"}), lambda p: {"notes": list(state["notes"])}))
    gateway.register(ActionSpec("note.add", frozenset({"local_reversible"}), add, undo=undo_add))
    gateway.register(ActionSpec("mail.send", frozenset({"external_send"}), send))
    gateway.register(ActionSpec("note.fail", frozenset({"local_reversible"}), fail, undo=lambda p, r: None))
    return gateway, state


def test_the_five_levels_are_named():
    assert LEVELS == ("observe", "prepare", "execute_reversible", "execute_consequential", "delegate")


def test_observe_only_reads(world):
    gateway, state = world
    assert act(gateway, "observe", "note.read", {}, idempotency_key="r1").status == "done"
    out = act(gateway, "observe", "note.add", {"text": "x"}, idempotency_key="a1")
    assert (out.status, out.code) == ("refused", "level_observe_only") and state["notes"] == []


def test_prepare_shows_the_exact_step_and_runs_nothing(world):
    gateway, state = world
    out = act(gateway, "prepare", "mail.send", {"to": "a@example.invalid"}, idempotency_key="p1")
    assert (out.status, out.exact_payload, out.category) == ("prepared", {"to": "a@example.invalid"}, 1)
    assert state["sent"] == [] and gateway.audit == []  # nothing ran, so nothing was audited


def test_reversible_work_runs_audited_and_can_be_undone(world):
    gateway, state = world
    out = act(gateway, "execute_reversible", "note.add", {"text": "buy milk"}, idempotency_key="a2")
    assert out.status == "done" and state["notes"] == ["buy milk"]
    assert [e.action for e in gateway.audit] == ["note.add"]
    assert gateway.undo(out.action_id).status == "done" and state["notes"] == []
    sent = act(gateway, "execute_reversible", "mail.send", {"to": "a@example.invalid"}, idempotency_key="s0")
    assert (sent.status, sent.code) == ("refused", "level_reversible_only") and state["sent"] == []


def test_consequential_work_runs_only_with_approval(world):
    gateway, state = world
    first = act(gateway, "execute_consequential", "mail.send", {"to": "a@example.invalid"}, idempotency_key="s1")
    assert first.status == "needs_approval" and state["sent"] == []
    assert gateway.grant(first.approval_id, by_owner=True)
    done = act(gateway, "execute_consequential", "mail.send", {"to": "a@example.invalid"}, idempotency_key="s1", approval_id=first.approval_id)
    assert done.status == "done" and state["sent"] == ["a@example.invalid"]


def test_an_unknown_level_or_action_is_refused(world):
    gateway, _ = world
    assert act(gateway, "autopilot", "note.read", {}, idempotency_key="u1").code == "unknown_level"
    assert act(gateway, "observe", "nothing", {}, idempotency_key="u2").code == "unknown_action"


def test_delegation_completes_within_its_bounds(world):
    gateway, state = world
    steps = [("note.add", {"text": "a"}), ("note.add", {"text": "b"}), ("note.read", {})]
    report = delegate(gateway, steps, key="d1", deadline=T0 + timedelta(minutes=5), clock=lambda: state["now"])
    assert report.status == "completed" and report.completed == ["note.add", "note.add", "note.read"] and report.not_run == 0
    assert state["notes"] == ["a", "b"]


def test_delegation_is_bounded_by_step_count_and_deadline(world):
    gateway, _ = world
    too_many = delegate(gateway, [("note.read", {})] * 3, key="d2", deadline=T0 + timedelta(minutes=5), clock=lambda: T0, max_steps=2)
    assert (too_many.status, too_many.detail) == ("refused", "too_many_steps")
    late = delegate(gateway, [("note.read", {})], key="d3", deadline=T0, clock=lambda: T0)
    assert (late.status, late.detail) == ("refused", "deadline_passed")


def test_a_deadline_reached_midway_stops_and_takes_back_what_ran(world):
    gateway, state = world
    ticks = iter([T0, T0, T0 + timedelta(minutes=10)] + [T0 + timedelta(minutes=10)] * 20)

    def clock():
        return next(ticks)

    steps = [("note.add", {"text": "a"}), ("note.add", {"text": "b"})]
    report = delegate(gateway, steps, key="d4", deadline=T0 + timedelta(minutes=5), clock=clock)
    assert report.status == "cancelled" and report.detail == "deadline_passed"
    assert state["notes"] == [] and report.not_run >= 1


def test_a_cancelled_delegation_runs_nothing_more(world):
    gateway, state = world
    report = delegate(gateway, [("note.add", {"text": "a"})], key="d5", deadline=T0 + timedelta(minutes=5), clock=lambda: T0, cancelled=lambda: True)
    assert report.status == "cancelled" and state["notes"] == []


def test_a_failed_step_is_reported_with_what_was_taken_back(world):
    gateway, state = world
    steps = [("note.add", {"text": "a"}), ("note.fail", {}), ("note.add", {"text": "c"})]
    report = delegate(gateway, steps, key="d6", deadline=T0 + timedelta(minutes=5), clock=lambda: T0)
    assert report.status in {"failed_rolled_back", "failed_partial"}
    assert report.completed == ["note.add"] and report.not_run == 2 and state["notes"] == []


def test_delegation_never_grants_an_approval(world):
    gateway, state = world
    report = delegate(
        gateway, [("note.add", {"text": "a"}), ("mail.send", {"to": "a@example.invalid"})], key="d7", deadline=T0 + timedelta(minutes=5), clock=lambda: T0
    )
    assert report.status == "needs_approval" and state["sent"] == []
