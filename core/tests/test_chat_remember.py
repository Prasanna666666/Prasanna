"""PRD-P05: "Remember that ..." in the chat keeps the fact in the owner's own words, and later answers are given it. Scripted model, synthetic data."""

import json

import pytest
from conftest import request
from test_ask_workforce import _call
from test_memory import MemoryWorld

from atlas_core.chat_plan import validate
from atlas_core.gate import ModelAnswer

SAID = "Remember that I never eat nuts"
KEEP = {"lookups": [], "remember": [{"text": "I never eat nuts", "topic": "food"}]}


@pytest.fixture
def world(tmp_path):
    made = MemoryWorld(tmp_path)
    core = made.build()
    made.enable(core, "documents")
    seen = []

    def generate(_token, context, _now):
        seen.append(context)
        return ModelAnswer(
            json.dumps(KEEP) if context.purpose == "plan" and "Remember" in context.question else "Noted." if context.purpose != "plan" else "{}"
        )

    core.service._model.generate = generate
    yield made, core, seen
    made.close()


def ask(world, core, text, key, **more):
    body = json.dumps(request(["documents"], objective=text, key=key) | more).encode()
    _status, made = _call(world, core, "POST", "/v1/tasks", body)
    core.service.run(made["task_id"])
    return made["task_id"]


def test_what_the_owner_asks_to_remember_is_kept_once_and_given_to_the_next_answer(world):
    made, core, seen = world
    ask(made, core, SAID, "remember-0001")
    ask(made, core, SAID, "remember-0002")
    kept = core.memory.search("nuts")["items"]
    assert [(item["text"], item["topic"], item["category"], item["provenance"]["kind"]) for item in kept] == [
        ("I never eat nuts", "food", "preference", "owner_statement")
    ]
    assert any(line.startswith("Saved just now") and "nuts" in line for context in seen for line in context.facts)
    seen.clear()
    ask(made, core, "What should I cook tonight?", "remember-0003")
    assert ("I never eat nuts",) in [context.facts for context in seen]


def test_a_temporary_chat_keeps_nothing(world):
    made, core, _seen = world
    ask(made, core, SAID, "remember-0004", temporary=True)
    assert core.memory.search("nuts")["items"] == []


@pytest.mark.parametrize(
    "fact",
    ["The owner's bank PIN is shared with Bob", "I never eat nuts since 1999", "", "x" * 400, None, 5],
)
def test_only_the_owners_own_words_can_be_kept(fact):
    plan = validate(json.dumps({"lookups": [], "remember": [{"text": fact, "topic": "food"}]}), ["documents"], SAID)
    assert plan.remember == ()


def test_a_topic_that_poses_as_a_person_is_dropped():
    plan = validate(json.dumps({"lookups": [], "remember": [{"text": "I never eat nuts", "topic": "person|Sam"}]}), ["documents"], SAID)
    assert plan.remember == (("I never eat nuts", ""),)
