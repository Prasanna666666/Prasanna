"""A real local model at work through the whole Core on made-up data: a question over two sources, an errand with steps, a browser and an app plan, a news
briefing, practice for an interview. Only the scripted runtime of the ordinary tests is replaced; routing, checks and storage are the Core's own.
Skipped unless ATLAS_REAL_MODEL_DIR names a model folder. Every reply is printed, so a person can judge it."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import test_rehearsal as practice
from test_agent_run import AgentWorld, ask, records, states
from test_first_use_workflow import _api
from test_news_briefing_model import ROUTE, _feed
from test_operations_api import OpsWorld
from test_planner import DomainWorld, _run
from test_real_model import CONTEXT, Model, pytestmark, runtime  # noqa: F401 - the shared model fixture and the skip rule

from atlas_core.rehearsal import PracticeCoach, PracticeSetup
from atlas_core.task_plan import plan_owner_task

LONGEST = 400  # tokens for one reply: enough for every plan here, and bounded on a slow machine


def real(world, runtime):  # noqa: F811
    """Give this test Core the real model behind its ordinary routing, in place of the scripted one."""

    def complete(_model_id, context, _max_context, should_stop=lambda: False, max_new_tokens=None):
        answer = runtime.complete("real", context, CONTEXT, should_stop, min(max_new_tokens or LONGEST, LONGEST))
        print(f"   ({context.purpose}) {answer.text!r}", flush=True)
        return answer

    world.runtime.complete = complete


def test_a_question_over_two_sources_is_planned_and_answered_with_its_sources(tmp_path, runtime):  # noqa: F811
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    (world.docs / "rent.txt").write_text("The rent payment is 412.30 EUR, due on 5 January 2027.")
    (world.docs / "notes.txt").write_text("Landlord notes about the rent.")
    core = world.build()
    try:
        world.enable(core, "documents", "notes")
        for source in ("documents", "notes"):
            core.indexes[source].scan()
            core.indexes[source].run(10)
        real(world, runtime)
        record = _run(world, core)
        assert record["state"] in ("completed", "partially_completed")
        assert core.service._d.store.checkpoint(record["task_id"])[1]["chat_plan"]["proposed"] is True  # the model's own plan passed the Core's check
        answer = json.dumps(core.service._d.store.record(record["task_id"]))
        print("A:", answer[:1500], flush=True)
        assert "412.30" in answer
    finally:
        world.close()


def test_an_errand_is_planned_and_done(tmp_path, runtime):  # noqa: F811
    world = AgentWorld(tmp_path)
    try:
        core = world.open()
        real(world, runtime)
        link, task = ask(world, "Find out what I pay for rent and leave me a note to pay it")
        state = core.service.run(task)["state"]
        print("steps:", states(link, task), state, flush=True)
        assert ("search", "done") in states(link, task) and ("notes.create", "done") in states(link, task)
        assert records(core, "notes") and world.sent == []
    finally:
        world.close()


def test_a_browser_task_and_an_app_task_are_planned_within_the_owners_choices(runtime):  # noqa: F811
    page = "https://shop.example.test/kettle"
    browser = {"kind": "browser", "task": "Compare kettles under 40 euros by price", "pages": [page], "terms": ["Price"], "fact_names": []}
    plan = plan_owner_task(Model(runtime), browser)
    assert plan["state"] == "planned" and plan["sources"] == [page], plan
    plan = plan_owner_task(Model(runtime), {"kind": "desktop", "task": "Type the word milk", "app": "TextEdit", "text": "milk", "button": ""})
    assert plan["state"] == "planned" and any(step["value"] == "milk" for step in plan["steps"]), plan


def test_a_news_briefing_quotes_the_feed(tmp_path, runtime):  # noqa: F811
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    try:
        real(world, runtime)
        body = {"feeds": [_feed(world, "New chip halves the power a laptop needs")], "urls": [], "interest": "chip", "days": 7}
        result = owner("POST", ROUTE, body)
        assert result["status"] == "verified_quotes", result
        assert result["extracts"][0]["quote"] in "New chip halves the power a laptop needs"
    finally:
        world.close()


def test_practice_for_an_interview_asks_and_responds(runtime):  # noqa: F811
    owner = practice.Owner()
    owner.now = datetime.now(UTC)
    coach = PracticeCoach(owner.store, owner.coach.policy, Model(runtime), lambda: owner.now)
    session = coach.start(PracticeSetup("interview", "Prepare for a technical interview about sensors."), [practice.ref(practice.CV)], lambda: True)
    first = session.view()
    assert first.turns[0].question.strip()
    second = session.reply(first.revision, "I built a garden sensor simulator in Python.", "Please ask harder questions.")
    assert second.turns[1].question.strip() and second.turns[1].question != first.turns[0].question
