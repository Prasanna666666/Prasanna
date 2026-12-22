"""The chat's planning call: the model proposes one query per source through the gate (no passages); chat_plan checks it; a rejected or
missing plan reads every permitted source with the owner's question. The reads themselves are unchanged."""

import json
import sys

import pytest

sys.path.insert(0, "tests")
from test_ask_workforce import DomainWorld, _call, request

from atlas_core.gate import ModelAnswer, ModelUnavailable


def _world(tmp_path, plan_reply):
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    (world.docs / "rent.txt").write_text("The rent payment is 412.30 EUR.")
    (world.docs / "notes.txt").write_text("Landlord notes about the rent.")
    core = world.build()
    world.enable(core, "documents", "notes")
    for source in ("documents", "notes"):
        core.indexes[source].scan()
        core.indexes[source].run(10)
    world.runtime.scripts["rent"] = {"mode": "honest", "answer": "Rent payment: 412.30 EUR.", "quote": "412.30", "lang": "en"}
    world.runtime.current = "rent"
    model = core.service._model
    original = model.generate
    planned_with = []

    def generate(token, context, now):
        if context.purpose == "plan":
            planned_with.append((context.question, context.passages))
            if plan_reply is ModelUnavailable:
                raise ModelUnavailable("none installed")
            return ModelAnswer(text=plan_reply)
        return original(token, context, now)

    model.generate = generate
    searched = []
    real = core.service._d.retriever.search

    def record(source_type, query):
        searched.append((source_type, query))
        return real(source_type, query)

    core.service._d.retriever.search = record
    return world, core, planned_with, searched


def _run(world, core):
    body = json.dumps(request(["documents", "notes"], objective="what did the rent cost?")).encode()
    _, created = _call(world, core, "POST", "/v1/ask/specialists", body)
    return core.service.run(created["task_id"])


def test_an_accepted_plan_reads_each_source_with_its_own_query(tmp_path):
    plan = json.dumps({"lookups": [{"source": "documents", "query": "rent payment"}, {"source": "notes", "query": "landlord rent"}]})
    world, core, planned_with, searched = _world(tmp_path, plan)
    try:
        record = _run(world, core)
        assert record["state"] == "completed"
        assert len(planned_with) == 1 and planned_with[0][1] == ()  # the planner sees the question and no passages
        assert sorted(searched) == [("documents", "rent payment"), ("notes", "landlord rent")]
        assert core.service._d.store.checkpoint(record["task_id"])[1]["chat_plan"]["proposed"] is True
    finally:
        world.close()


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        json.dumps({"lookups": [{"source": "mail", "query": "rent"}]}),  # a source the owner does not permit
        json.dumps({"lookups": [{"source": ["documents"], "query": "rent"}]}),  # a non-string source
        json.dumps({"lookups": [{"source": "documents", "query": "x" * 400}]}),  # too long
    ],
)
def test_a_rejected_plan_reads_every_source_with_the_owners_question(tmp_path, reply):
    world, core, _, searched = _world(tmp_path, reply)
    try:
        record = _run(world, core)
        assert record["state"] == "completed"
        assert sorted(searched) == [("documents", "what did the rent cost?"), ("notes", "what did the rent cost?")]
        assert core.service._d.store.checkpoint(record["task_id"])[1]["chat_plan"]["proposed"] is False
    finally:
        world.close()


def test_with_no_model_the_task_still_reads_with_the_owners_question(tmp_path):
    world, core, _, searched = _world(tmp_path, ModelUnavailable)
    try:
        record = _run(world, core)
        assert record["state"] == "completed"
        assert sorted(searched) == [("documents", "what did the rent cost?"), ("notes", "what did the rent cost?")]
    finally:
        world.close()


def test_a_source_the_plan_leaves_out_is_not_searched_and_is_named_as_not_planned(tmp_path):
    plan = json.dumps({"lookups": [{"source": "documents", "query": "rent payment"}]})  # notes is permitted but not chosen
    world, core, _, searched = _world(tmp_path, plan)
    try:
        record = _run(world, core)
        assert record["state"] == "completed"
        assert searched == [("documents", "rent payment")]  # notes is never read
        saved = core.service._d.store.checkpoint(record["task_id"])[1]
        assert saved["chat_plan"]["skipped"] == ["notes"]
        assert saved["planner_skipped"] == [{"source_type": "notes", "reason_code": "not_planned"}]
    finally:
        world.close()
