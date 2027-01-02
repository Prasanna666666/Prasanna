"""CHAT-01, PRD-4-15: a question that must combine sources is worked out by one specialist per source before the answer is written. Synthetic data only."""

from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import KEY, World

from atlas_core import ask_workforce, chat_plan
from atlas_core.gate import ModelAnswer
from atlas_core.mlx_runtime import build_prompt
from atlas_core.records import Record

OWNER = "owner-mac-0001"
QUESTION = "Does my dentist visit clash with my Lisbon trip?"


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    made.extra = {"edits_key": KEY + "e", "search_own_records": True}
    yield made
    made.close()


def _wait(check):
    for _ in range(800):
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("not reached in time")


def _ask(world, team: bool, fail: str = "", fits: bool = False):
    """One question over the calendar and the notes. Returns the core, the task and every model call's context."""
    world.clients.register(OWNER, Ed25519PrivateKey.generate().public_key(), owner=True)
    core = world.build()
    core.edits.create(Record("trip-1", "travel", "2027-01-21", "Lisbon trip", {"starts": "2027-01-21T08:00:00+00:00", "destination": "Lisbon"}), origin="owner")
    core.edits.create(Record("proj-1", "projects", "2027-01-21", "Dentist visit in Lisbon week", {"status": "open", "due_on": "2027-01-21"}), origin="owner")
    core.start()
    world.enable(core, "calendar", "notes")
    _wait(lambda: core.indexes["calendar"].coverage()["complete"] and core.indexes["notes"].coverage()["complete"])
    contexts = []

    def generate(context, *args, **kwargs):
        contexts.append(context)
        if context.purpose == "plan":
            lookups = [{"source": "calendar", "query": "Lisbon trip"}, {"source": "notes", "query": "dentist visit"}]
            return ModelAnswer(json.dumps({"lookups": lookups} | ({"team": True} if team else {})))
        if context.purpose == "specialist":
            source = context.passages[0]["evidence"]["source_type"]
            return ModelAnswer("" if source == fail else f"SYNTHETIC NOTE from {source}")
        passage = context.passages[0]
        line = next(line for line in passage["text"].splitlines() if line.strip())
        return ModelAnswer(line, ({"evidence": passage["evidence"], "quote": line},))

    core.gateway.generate = generate
    build = core.service._builder.build

    def too_long_for_one(*args, **kwargs):
        context = build(*args, **kwargs)
        return context if fits or context.purpose != "answer" else replace(context, truncated=True)

    core.service._builder.build = too_long_for_one
    request = {
        "objective": QUESTION,
        "source_scope": ["calendar", "notes"],
        "budget": {"max_seconds": 60, "max_retries": 1},
        "idempotency_key": f"synthetic-team-{team}-{fail or 'none'}",
        "_specialist": True,
    }
    record, _ = core.service.submit(request, OWNER)
    _wait(lambda: core.tasks.record(record["task_id"])["state"] in ("completed", "partially_completed", "failed"))
    return core, record["task_id"], contexts


def test_each_specialist_sees_only_its_own_source_and_the_writer_gets_their_notes(world):
    core, task, contexts = _ask(world, team=True)
    specialists = [c for c in contexts if c.purpose == "specialist"]
    assert [{p["evidence"]["source_type"] for p in c.passages} for c in specialists] == [{"calendar"}, {"notes"}]
    writer = next(c for c in contexts if c.purpose == "answer")
    assert [text for _, text in writer.notes] == ["SYNTHETIC NOTE from calendar", "SYNTHETIC NOTE from notes"]
    assert {p["evidence"]["source_type"] for p in writer.passages} == {"calendar", "notes"}  # the writer still has every passage
    prompt = build_prompt(writer)
    assert "SPECIALIST NOTES (data):" in prompt and "SYNTHETIC NOTE from notes" in prompt
    assert "SYNTHETIC NOTE" not in json.dumps(core.tasks.checkpoint(task)[1])  # a draft between specialists is never stored
    assert [(s["source_type"], s["done"]) for s in core.service.work(task)["steps"] if s["kind"] == "think"] == [("calendar", True), ("notes", True)]


def test_a_question_that_does_not_combine_sources_uses_the_writer_alone(world):
    _, _, contexts = _ask(world, team=False)
    assert [c.purpose for c in contexts][:2] == ["plan", "answer"] and not any(c.notes for c in contexts)


def test_a_specialist_with_nothing_to_say_is_left_out_and_the_answer_is_still_written(world):
    core, task, contexts = _ask(world, team=True, fail="notes")
    assert [text for _, text in next(c for c in contexts if c.purpose == "answer").notes] == ["SYNTHETIC NOTE from calendar"]
    assert core.tasks.record(task)["state"] in ("completed", "partially_completed")


def test_a_team_needs_two_chosen_sources_that_gave_something():
    plan = chat_plan.validate(
        '{"lookups": [{"source": "mail", "query": "a"}, {"source": "finance", "query": "b"}], "team": true}', ["mail", "finance", "health"], "q"
    )
    assert plan.team and plan.named == ("mail", "finance")
    assert not chat_plan.validate('{"lookups": [{"source": "mail", "query": "a"}], "team": true}', ["mail"], "q").team
    stored = {"team": True, "named": ["mail", "finance"]}
    both = [{"evidence": {"source_type": "mail"}}, {"evidence": {"source_type": "finance"}}]
    assert ask_workforce.thinkers(stored, both) == [("mail", "communications"), ("finance", "finance")]
    assert ask_workforce.thinkers(stored, both[:1]) == [] and ask_workforce.thinkers(stored | {"team": False}, both) == []


def test_no_helper_runs_when_the_writer_holds_every_passage(world):
    _, _, contexts = _ask(world, team=True, fits=True)
    assert [c.purpose for c in contexts][:2] == ["plan", "answer"] and not any(c.notes for c in contexts)
