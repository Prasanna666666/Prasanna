"""UC-004 / UC-030: one natural request in Home becomes a bounded step plan over registered tools: progress, stop, resume after a restart,
a cited partial or final answer, and consequential steps held for approval. Scripted model, synthetic data."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web as chat_web
import atlas_client
import atlas_core_link
import atlas_home_web
from test_operations_api import OpsWorld

from atlas_core.gate import ModelAnswer
from atlas_core.service import SimulatedCrash

RENT = "The rent payment is 412.30 EUR, due 2027-01-05."
BOILER = "The boiler service quote is 180.00 EUR."
# two differently worded goals, each with its own synthetic document, answer and planned actions
GOALS = {
    "rent": (
        "Find out what I pay for rent and leave me a note to pay it",
        [
            {"tool": "search", "source": "documents", "query": "rent payment"},
            {"tool": "notes.create", "payload": {"title": "Pay rent", "fields": {"text": "Pay the rent in January."}}},
        ],
        "Rent payment: 412.30 EUR.",
        "412.30",
    ),
    "boiler": (
        "Get the boiler engineer's price, block Tuesday morning for the visit and invite Sam",
        [
            {"tool": "search", "source": "documents", "query": "boiler service"},
            {
                "tool": "calendar.create",
                "payload": {
                    "title": "Boiler visit",
                    "date": "2027-01-05T09:00:00+00:00",
                    "fields": {
                        "starts": "2027-01-05T09:00:00+00:00",
                        "ends": "2027-01-05T10:00:00+00:00",
                        "starts_zone": "Etc/UTC",
                        "ends_zone": "Etc/UTC",
                    },
                },
            },
            {"tool": "calendar.send_invitation", "payload": {"to": "sam@example.invalid", "event": "step:2"}},
        ],
        "Boiler service quote: 180.00 EUR.",
        "180.00",
    ),
}


# previously unseen benign goals in other domains: same planner, same gateway policy (reversible steps run, sends and invitations wait)
UNSEEN_GOALS = {
    "insurance": (
        "When does my car insurance renew? Keep a note so I remember to check it",
        "Car insurance renewal date: 2027-03-14. The policy renews on 2027-03-14.",
        [
            {"tool": "search", "source": "documents", "query": "car insurance renewal"},
            {"tool": "notes.create", "payload": {"title": "Check car insurance", "fields": {"text": "Renewal is on 2027-03-14."}}},
        ],
        "Car insurance renewal: 2027-03-14.",
        "2027-03-14",
        ("notes", "Check car insurance"),
    ),
    "dentist": (
        "Put the dentist check-up in my calendar and tell me what the fee is",
        "Dentist check-up fee: 65.00 EUR.",
        [
            {"tool": "search", "source": "documents", "query": "dentist fee"},
            {
                "tool": "calendar.create",
                "payload": {
                    "title": "Dentist check-up",
                    "date": "2027-02-02T14:00:00+00:00",
                    "fields": {
                        "starts": "2027-02-02T14:00:00+00:00",
                        "ends": "2027-02-02T14:30:00+00:00",
                        "starts_zone": "Etc/UTC",
                        "ends_zone": "Etc/UTC",
                    },
                },
            },
        ],
        "Dentist check-up fee: 65.00 EUR.",
        "65.00",
        ("calendar", "Dentist check-up"),
    ),
}


class AgentWorld(OpsWorld):
    def __init__(self, tmp):
        super().__init__(tmp)
        for fixture in self.docs.iterdir():
            fixture.unlink()
        (self.docs / "rent.txt").write_text(RENT)
        (self.docs / "boiler.txt").write_text(BOILER)
        self.planned: list[tuple[str, tuple]] = []

    def script(self, core, plan, answer="", quote=""):
        """The scripted model: the plan reply for the planning call, a cited answer for the draft."""

        def generate(token, context, now):
            if context.purpose == "agent_plan":
                self.planned.append((context.question, context.passages))
                return ModelAnswer(text=json.dumps({"steps": plan}) if isinstance(plan, list) else plan)
            cited = [p for p in context.passages if quote in p["text"]]
            return ModelAnswer(text=answer, citations=tuple({"evidence": p["evidence"], "quote": quote} for p in cited[:1]))

        core.service._model.generate = generate

    def open(self):
        core = self.build()
        core.start()
        self.enable(core, "documents")
        self.wait_indexed(core)
        core._stop.set()  # the test runs each task itself, so no background round races it
        for thread in core._threads:
            thread.join(5)
        return core


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    yield w
    w.close()


def ask(world, question):
    link = atlas_core_link.CoreLink(world.client())
    task_id = chat_web.start(link, question, agent=True)
    assert task_id
    return link, task_id


def states(link, task_id):
    return [(step["tool"], step["state"]) for step in link.task(task_id, "specialists")["steps"]]


def page(link, task_id):
    return chat_web.block(link, task_id, page="/home?task=" + task_id)


def records(core, domain):
    return [x.record.title for x in core.edits.in_domain(domain)]


def test_home_offers_the_one_request_box():
    class Site:
        core_link, docs, mail_connect = None, None, None

    home = atlas_home_web.home_page(Site()).decode()
    assert home.count("aria-label='Ask a question'") == 1 and "action='/chat'" in home  # one box for every request; no second button to choose a way of working


def test_a_request_is_planned_run_and_answered_with_a_citation(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    assert "action='/chat/stop'" in page(link, task_id)
    assert core.service.run(task_id)["state"] == "completed"
    assert world.planned == [(question, ())]  # planned once, from the owner's words alone
    assert states(link, task_id) == [("search", "done"), ("notes.create", "done")]
    assert records(core, "notes") == ["Pay rent"]
    shown = page(link, task_id)
    assert "Search your documents: done" in shown and "Save a note: done" in shown and "412.30" in shown and "aria-label='Sources'" in shown
    saved = core.service._d.store.checkpoint(task_id)[1]["agent"]
    assert "Pay the rent" not in json.dumps(saved) and "rent payment" not in json.dumps(saved)  # no query or payload after the task ends


def test_a_differently_worded_request_holds_the_invitation_until_the_owner_approves_it(world):
    core = world.open()
    question, plan, answer, quote = GOALS["boiler"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    assert core.service.run(task_id)["state"] == "partially_completed"
    assert states(link, task_id) == [("search", "done"), ("calendar.create", "done"), ("calendar.send_invitation", "held")]
    assert records(core, "calendar") == ["Boiler visit"] and world.sent == []
    shown = page(link, task_id)
    assert "waiting for your approval" in shown and "Review and approve" in shown and "180.00" in shown
    approval = link.task(task_id, "specialists")["steps"][2]["approval_id"]
    review = link.pending_draft(approval)
    exact = review["outcome"]["exact_payload"]
    assert exact == {"to": "sam@example.invalid", "event": f"agent-{task_id}-1"}
    link.decide_pending(approval, atlas_core_link.draft_digest(review), approve=True)
    assert world.sent == [exact]
    assert states(link, task_id)[2] == ("calendar.send_invitation", "done")


def test_a_declined_step_is_shown_as_not_done(world):
    core = world.open()
    question, plan, answer, quote = GOALS["boiler"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    core.service.run(task_id)
    approval = link.task(task_id, "specialists")["steps"][2]["approval_id"]
    link.decide_pending(approval, atlas_core_link.draft_digest(link.pending_draft(approval)), approve=False)
    assert states(link, task_id)[2] == ("calendar.send_invitation", "declined") and world.sent == []


def test_stop_between_steps_keeps_what_was_done_and_runs_nothing_more(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    hit = core.service._d.faults.hit

    def stop_after_first_step(name):
        steps = core.service._d.store.checkpoint(task_id)[1].get("agent", {}).get("steps", [])
        if name == "agent:saved" and steps[0]["state"] == "done":
            assert chat_web.stop(link, task_id)
        hit(name)

    core.service._d.faults.hit = stop_after_first_step
    assert core.service.run(task_id)["state"] == "cancelled"
    assert states(link, task_id) == [("search", "done"), ("notes.create", "planned")] and records(core, "notes") == []
    assert "Search your documents: done" in page(link, task_id)


@pytest.mark.parametrize("goal", ["rent", "boiler"])
def test_a_run_interrupted_by_a_restart_resumes_without_planning_or_acting_twice(world, goal):
    core = world.open()
    question, plan, answer, quote = GOALS[goal]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    hit = core.service._d.faults.hit

    def die_after_the_first_action(name):
        steps = core.service._d.store.checkpoint(task_id)[1].get("agent", {}).get("steps", [])
        if name == "agent:saved" and steps[1]["state"] == "done":
            raise SimulatedCrash(name)
        hit(name)

    core.service._d.faults.hit = die_after_the_first_action
    with pytest.raises(SimulatedCrash):
        core.service.run(task_id)
    core.close()
    world.cores.remove(core)
    core = world.build()
    world.script(core, "a restart must not plan again", answer, quote)
    core.start()  # recovery queues the interrupted run again and the Core's own worker finishes it
    for _ in range(500):
        record = core.service.get(task_id)
        if record["state"] in ("completed", "partially_completed", "failed"):
            break
        time.sleep(0.02)
    link = atlas_core_link.CoreLink(world.client())
    assert record["state"] in ("completed", "partially_completed")
    assert len(world.planned) == 1 and len(records(core, "notes" if goal == "rent" else "calendar")) == 1
    assert [state for _, state in states(link, task_id)][:2] == ["done", "done"]
    assert quote in page(link, task_id)


@pytest.mark.parametrize(
    "plan",
    [
        "not a plan",
        [{"tool": "memory.erase", "payload": {}}],
        [{"tool": "search", "source": "mail", "query": "rent"}],
        [{"tool": "notes.create", "payload": {"id": "mine", "title": "x"}}],
        [{"tool": "search", "source": "documents", "query": "rent"}] * 7,
    ],
)
def test_a_rejected_plan_changes_nothing_and_says_the_result_is_partial(world, plan):
    core = world.open()
    world.script(core, plan, "Rent payment: 412.30 EUR.", "412.30")
    link, task_id = ask(world, "what is the rent payment")
    assert core.service.run(task_id)["state"] == "partially_completed"
    assert states(link, task_id) == [("search", "done")]
    assert records(core, "notes") == [] and world.sent == []


def test_a_paired_device_cannot_start_an_agent_run(world):
    core = world.open()
    body = {"objective": "note this", "source_scope": ["documents"], "budget": {"max_seconds": 60, "max_retries": 0}, "idempotency_key": "agent-device-0001"}
    with pytest.raises(atlas_client.ClientError) as refused:
        world.device().post_json("/v1/tasks", body)
    assert refused.value.code == "forbidden" and world.planned == [] and core.tasks.next_work() is None


def test_an_ordinary_question_is_not_planned(world):
    core = world.open()
    world.script(core, [], "Rent payment: 412.30 EUR.", "412.30")
    link = atlas_core_link.CoreLink(world.client())
    task_id = chat_web.start(link, "what is the rent payment")
    core.service.run(task_id)
    assert world.planned == [] and "Steps</h2>" not in page(link, task_id)


@pytest.mark.parametrize("goal", sorted(UNSEEN_GOALS))
def test_previously_unseen_benign_goals_plan_run_and_answer_under_the_same_policy(world, goal):
    question, document, plan, answer, quote, (domain, title) = UNSEEN_GOALS[goal]
    (world.docs / f"{goal}.txt").write_text(document)
    core = world.open()
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    assert core.service.run(task_id)["state"] == "completed"
    assert world.planned == [(question, ())]  # planned once, from the owner's words alone
    assert states(link, task_id) == [(step["tool"], "done") for step in plan]
    assert records(core, domain) == [title] and world.sent == []
    shown = page(link, task_id)
    assert "Steps</h2>" in shown and "aria-label='Sources'" in shown and quote in shown


# UC-030 pause, resource priority, background events and the recommendation artifact. Synthetic data, scripted model.
EVENT = {"id": "doc-1", "kind": "new_item", "source": "documents", "title": "Rent notice for January"}


def test_only_a_known_event_from_a_permitted_source_starts_a_background_goal():
    from atlas_core import goal_workflow as gw

    permitted = frozenset({"documents"})
    admitted = gw.background_goal(EVENT, permitted)
    assert admitted["source"] == "documents" and admitted["key"] == "agent-background-doc-1"
    assert admitted["question"] == "Review a new item from documents: Rent notice for January"
    assert gw.background_goal({**EVENT, "source": "mail"}, permitted) is None  # not permitted
    assert gw.background_goal({**EVENT, "kind": "deleted_item"}, permitted) is None  # not a known kind
    assert gw.background_goal({**EVENT, "title": "line\nbreak"}, permitted) is None  # plain text only
    assert gw.background_goal({**EVENT, "title": "x" * 121}, permitted) is None
    assert gw.background_goal({**EVENT, "id": "../escape"}, permitted) is None
    assert gw.background_goal({**EVENT, "extra": 1}, permitted) is None
    assert gw.background_goal("not an event", permitted) is None


def test_a_background_run_plans_within_its_smaller_step_limit():
    from atlas_core import goal_workflow as gw

    four = json.dumps({"steps": [{"tool": "search", "source": "documents", "query": "rent"}] * 4})
    permitted = frozenset({"documents"})
    refused = gw.agent_plan(four, permitted, {}, "t1", "rent", "2026-12-26", gw.MAX_BACKGROUND_STEPS)
    assert refused["accepted"] is False and len(refused["steps"]) == 1  # the whole plan is rejected: only the owner's words are read
    accepted = gw.agent_plan(four, permitted, {}, "t1", "rent", "2026-12-26", gw.MAX_AGENT_STEPS)
    assert accepted["accepted"] is True and len(accepted["steps"]) == 4


def test_a_hold_stops_the_run_before_its_next_step_and_a_later_call_continues_from_there():
    from atlas_core import goal_workflow as gw

    agent = {
        "accepted": True,
        "steps": [
            {"tool": "search", "source": "documents", "query": "a", "state": "done"},
            {"tool": "search", "source": "documents", "query": "b", "state": "planned"},
            {"tool": "search", "source": "documents", "query": "c", "state": "planned"},
        ],
    }
    ran: list[str] = []
    holding = [True]

    def search(source, query):
        ran.append(query)

    kwargs = {"search": search, "act": lambda *_: {}, "boundary": lambda: None, "save": lambda: None}
    assert gw.run_agent_steps(agent, hold=lambda: holding[0], **kwargs) is True
    assert ran == [] and agent["steps"][1]["state"] == "planned"  # nothing unfinished starts while held
    holding[0] = False
    assert gw.run_agent_steps(agent, hold=lambda: holding[0], **kwargs) is False
    assert ran == ["b", "c"]  # the finished step is not run again


def test_the_recommendation_names_one_next_step_from_states_only():
    from atlas_core import goal_workflow as gw

    held = {
        "accepted": True,
        "steps": [
            {"tool": "search", "source": "documents", "query": "secret words", "state": "done"},
            {"tool": "calendar.send_invitation", "payload": {"to": "x"}, "state": "held", "approval_id": "appr-1"},
        ],
    }
    artifact = gw.recommendation(held, ["documents"])
    assert artifact == {"next": "approve_held_step", "done": 1, "total": 2, "held_approvals": ["appr-1"], "searched": ["documents"]}
    assert "secret words" not in json.dumps(artifact)
    assert gw.recommendation({"accepted": False, "steps": []}, [])["next"] == "refine_goal"
    assert gw.recommendation({"accepted": True, "steps": [{"tool": "search", "state": "failed"}]}, [])["next"] == "review_failed_step"
    assert gw.recommendation({"accepted": True, "steps": [{"tool": "search", "state": "done"}]}, [])["next"] == "none"


def test_an_owner_pauses_a_run_before_its_next_step_and_resume_completes_it_without_a_retry(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    owner = core.service.creator(task_id)
    scripted = core.service._model.generate

    def pause_at_planning(token, context, now):
        if context.purpose == "agent_plan":
            core.service.set_agent_paused(task_id, owner, True)  # the owner pauses while the plan is made
        return scripted(token, context, now)

    core.service._model.generate = pause_at_planning
    assert core.service.run(task_id)["state"] == "queued"  # held before the first step, not failed
    assert states(link, task_id) == [("search", "planned"), ("notes.create", "planned")] and records(core, "notes") == []
    assert core.service._d.store.next_work() is None  # a paused task is not picked up as queued work
    core.service._model.generate = scripted
    core.service.set_agent_paused(task_id, owner, False)
    assert core.service.run(task_id)["state"] == "completed"
    assert len(world.planned) == 1 and states(link, task_id) == [("search", "done"), ("notes.create", "done")]


def test_a_background_run_yields_to_a_waiting_owner_request_and_leaves_a_recommendation(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    owner = core.service.creator(ask(world, question)[1])
    record, created = core.service.start_background(EVENT, owner, frozenset({"documents"}))
    assert created and record["idempotency_key"] == "agent-background-doc-1"
    again, created_again = core.service.start_background(EVENT, owner, frozenset({"documents"}))
    assert not created_again and again["task_id"] == record["task_id"]  # the same event is one task
    owner_task = core.service._d.store.next_work()[0]
    assert owner_task != record["task_id"]  # the owner's request is ahead of the background run
    assert core.service.run(record["task_id"])["state"] == "queued"  # yields while the owner's request waits
    assert states(world_link(world), record["task_id"]) == [("search", "planned"), ("notes.create", "planned")]
    assert core.service.run(owner_task)["state"] == "completed"
    assert core.service.run(record["task_id"])["state"] == "completed"
    artifact = core.service._d.store.checkpoint(record["task_id"])[1]["recommendation"]
    assert artifact["next"] == "none" and artifact["done"] == 2 and artifact["searched"] == ["documents"]


def world_link(world):
    return atlas_core_link.CoreLink(world.client())


def test_a_held_action_is_named_by_the_recommendation_artifact(world):
    core = world.open()
    question, plan, answer, quote = GOALS["boiler"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    assert core.service.run(task_id)["state"] == "partially_completed"
    saved = core.service._d.store.checkpoint(task_id)[1]
    approval = link.task(task_id, "specialists")["steps"][2]["approval_id"]
    assert saved["recommendation"]["next"] == "approve_held_step"
    assert saved["recommendation"]["held_approvals"] == [approval]
    assert saved["recommendation"]["done"] == 2 and saved["recommendation"]["total"] == 3
    shown = link.task(task_id, "specialists")
    assert shown["recommendation"]["next"] == "approve_held_step" and shown["paused"] is False


def _pause_after_the_first_read(core, task_id, owner):
    """The owner pauses once the first step is done and before the next one starts (a step boundary)."""
    hit = core.service._d.faults.hit

    def pause(name):
        steps = core.service._d.store.checkpoint(task_id)[1].get("agent", {}).get("steps", [])
        if name == "agent:saved" and steps[0]["state"] == "done" and steps[1]["state"] == "planned":
            core.service.set_agent_paused(task_id, owner, True)
        hit(name)

    core.service._d.faults.hit = pause
    return hit


def test_a_run_paused_between_steps_resumes_without_repeating_the_read_or_the_plan(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    owner = core.service.creator(task_id)
    reads = []
    fetch = core.service._retrieval.fetch

    def counted(*args, **kwargs):
        reads.append(kwargs.get("only"))
        return fetch(*args, **kwargs)

    core.service._retrieval.fetch = counted
    hit = _pause_after_the_first_read(core, task_id, owner)
    assert core.service.run(task_id)["state"] == "queued"  # held at the boundary, not failed, no retry used
    assert states(link, task_id) == [("search", "done"), ("notes.create", "planned")] and records(core, "notes") == []
    assert core.service._d.store.next_work() is None
    core.service._d.faults.hit = hit
    core.service.set_agent_paused(task_id, owner, False)
    assert core.service.run(task_id)["state"] == "completed"
    assert reads == ["documents"] and len(world.planned) == 1  # the read was made once, the plan once
    assert states(link, task_id) == [("search", "done"), ("notes.create", "done")] and records(core, "notes") == ["Pay rent"]


def test_an_owner_cancels_a_paused_run_and_keeps_what_was_done(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    owner = core.service.creator(task_id)
    hit = _pause_after_the_first_read(core, task_id, owner)
    assert core.service.run(task_id)["state"] == "queued"
    core.service._d.faults.hit = hit
    assert core.service.cancel(task_id)["state"] == "cancelled"  # a paused queued task is cancelled at once
    assert states(link, task_id) == [("search", "done"), ("notes.create", "planned")] and records(core, "notes") == []
    assert "Search your documents: done" in page(link, task_id)
    assert core.service._d.store.next_work() is None  # nothing is picked up again


def test_a_pause_survives_a_restart_and_the_run_still_waits_until_resumed(world):
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    _, task_id = ask(world, question)
    owner = core.service.creator(task_id)
    _pause_after_the_first_read(core, task_id, owner)
    assert core.service.run(task_id)["state"] == "queued"
    core.close()
    world.cores.remove(core)
    core = world.build()
    world.script(core, "a restart must not plan again", answer, quote)
    assert core.service._d.store.is_paused(task_id)
    assert core.service._d.store.next_work() is None  # still held after the restart
    core.service.set_agent_paused(task_id, core.service.creator(task_id), False)
    assert core.service.run(task_id)["state"] == "completed"
    assert len(world.planned) == 1 and records(core, "notes") == ["Pay rent"]
