"""The model may ask for one more search inside a draft (skill_calls). The search runs under the same grants, the passages it adds can be
cited, a call that cannot run is refused and never shown, and the loop is bounded. Synthetic data only."""

import json
import sys

sys.path.insert(0, "tests")
from test_ask_workforce import _call
from test_planner import _run, _world

from atlas_core import skill_calls
from atlas_core.gate import ModelAnswer


def _answer(world, core, record):
    return _call(world, core, "GET", f"/v1/tasks/{record['task_id']}/answer")[1]


def _script(world, core, replies):
    """Answer-purpose calls take the next reply from `replies`; each reply is a dict (a call, or an answer with citations by passage text)."""
    model = core.service._model
    inner = model.generate
    seen = []

    def generate(token, context, now):
        if context.purpose != "answer":
            return inner(token, context, now)
        seen.append([p["text"] for p in context.passages])
        reply = replies.pop(0) if replies else {"text": "no more replies"}
        if "cite_text" in reply:
            cited = [p for p in context.passages if reply["cite_text"] in p["text"]]
            return ModelAnswer(
                text=reply["answer"],
                citations=tuple({"evidence": p["evidence"], "quote": reply["cite_text"]} for p in cited[:1]),
            )
        return ModelAnswer(text=json.dumps(reply))

    model.generate = generate
    return seen


def test_a_search_the_model_asks_for_runs_and_its_passage_can_be_cited(tmp_path):
    world, core, _, searched = _world(tmp_path, "not json")
    try:
        seen = _script(
            world,
            core,
            [
                {"skill": "search-sources", "args": {"query": "landlord"}},
                {"answer": "Landlord notes about the rent.", "cite_text": "Landlord notes"},
            ],
        )
        record = _run(world, core)
        envelope = _answer(world, core, record)
        assert envelope["answer"] == "Landlord notes about the rent."
        assert envelope["citations"] and envelope["verification"]["citation_failures"] == []  # the cited passage came from the model's own search
        assert ("notes", "landlord") in searched  # the search ran through the gated retriever
        assert any("Landlord notes" in text for text in seen[1])  # the second draft sees the new passage
        saved = core.service._d.store.checkpoint(record["task_id"])[1]
        assert saved["skill_calls"] == 1 and "landlord" not in str(saved["skill_calls"])  # a count is kept, never the query words
    finally:
        world.close()


def test_a_call_that_cannot_run_is_refused_and_its_text_is_never_shown(tmp_path):
    world, core, _, _ = _world(tmp_path, "not json")
    try:
        _script(world, core, [{"skill": "delete-everything", "args": {}}])
        record = _run(world, core)
        envelope = _answer(world, core, record)
        assert envelope["answer"] == skill_calls.REFUSED_TEXT and envelope["citations"] == []
    finally:
        world.close()


def test_compute_total_is_refused_until_its_figures_have_a_stored_source(tmp_path):
    world, core, _, _ = _world(tmp_path, "not json")
    try:
        _script(world, core, [{"skill": "compute-total", "args": {"month": "2026-10", "kind": "expense"}}])
        record = _run(world, core)
        assert _answer(world, core, record)["answer"] == skill_calls.REFUSED_TEXT
    finally:
        world.close()


def test_the_loop_is_bounded_when_the_model_keeps_asking(tmp_path):
    world, core, _, searched = _world(tmp_path, "not json")
    try:
        _script(world, core, [{"skill": "search-sources", "args": {"query": f"rent {n}"}} for n in range(10)])
        record = _run(world, core)
        assert _answer(world, core, record)["answer"] == skill_calls.REFUSED_TEXT
        assert len({query for _, query in searched if query.startswith("rent ")}) <= skill_calls.MAX_CALLS  # two sources per round, so count rounds by query
    finally:
        world.close()
