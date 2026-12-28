"""UC-004 / UC-030: an ordinary chat message that asks for something to be done becomes an errand, with the same checks and approvals. Scripted model."""

import json

import atlas_chat_web as chat_web
import atlas_core_link
import pytest
from test_agent_run import GOALS, AgentWorld, records, states

from atlas_core.gate import ModelAnswer


@pytest.fixture
def world(tmp_path):
    made = AgentWorld(tmp_path)
    yield made
    made.close()


def run(world, goal, *, do=True):
    core = world.open()
    question, steps, answer, quote = GOALS[goal]
    seen = []

    def generate(_token, context, _now):
        if context.purpose == "plan":
            return ModelAnswer(json.dumps({"lookups": [{"source": "documents", "query": goal}], "do": do}))
        if context.purpose == "agent_plan":
            return ModelAnswer(json.dumps({"steps": steps}))
        seen.append(context.facts)
        cited = [p for p in context.passages if quote in p["text"]]
        return ModelAnswer(answer, tuple({"evidence": p["evidence"], "quote": quote} for p in cited[:1]))

    core.service._model.generate = generate
    link = atlas_core_link.CoreLink(world.client())
    task_id = chat_web.start(link, question)  # no choice of a way of working: just the message
    return core, link, task_id, core.service.run(task_id)["state"], seen


def test_a_message_that_asks_for_a_note_makes_it_and_the_answer_knows(world):
    core, link, task_id, state, seen = run(world, "rent")
    assert state == "completed" and states(link, task_id) == [("search", "done"), ("notes.create", "done")]
    assert records(core, "notes") == ["Pay rent"]
    assert any("already done" in line and "Pay rent" in line for facts in seen for line in facts)
    assert "Save a note: done" in chat_web.block(link, task_id, page="/home?task=" + task_id)


def test_an_invitation_still_waits_for_the_owner(world):
    _core, link, task_id, state, seen = run(world, "boiler")
    assert state == "partially_completed" and states(link, task_id)[2] == ("calendar.send_invitation", "held") and world.sent == []
    assert any("waits for the owner's approval" in line for facts in seen for line in facts)


def test_a_question_stays_a_question(world):
    core, _link, _task_id, state, _seen = run(world, "rent", do=False)
    assert state == "completed" and records(core, "notes") == []
