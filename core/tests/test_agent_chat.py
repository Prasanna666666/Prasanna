"""The chat agent: the model decides the lookups; citations must come from results it received; no model shows the raw results."""

from __future__ import annotations

import json

from atlas_core import agent_chat


def _fetch_one(query, filters):
    return {"state": "ok", "results": [{"source_type": "documents", "source_id": "doc-1", "title": "Boiler invoice", "text": "Repair: £120"}], "coverage": []}


def _script(*replies):
    queue = list(replies)
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return queue.pop(0)

    return ask, prompts


def test_the_model_looks_up_then_answers_with_a_cited_item():
    ask, prompts = _script(
        json.dumps({"action": "fetch", "query": "boiler repair cost"}),
        json.dumps({"action": "answer", "text": "The boiler repair cost £120.", "cite": ["doc-1"]}),
    )
    out = agent_chat.answer("What did the boiler repair cost?", fetch=_fetch_one, ask=ask)
    assert out["state"] == "answered" and out["citations"] == ["doc-1"] and out["text"] == "The boiler repair cost £120."
    assert out["lookups"] == [{"query": "boiler repair cost", "filters": None}]
    assert "Repair: £120" in prompts[1]  # the model received the lookup result before answering


def test_an_answer_citing_something_no_lookup_returned_is_refused():
    ask, _ = _script(json.dumps({"action": "answer", "text": "£999", "cite": ["invented-9"]}))
    out = agent_chat.answer("q", fetch=_fetch_one, ask=ask)
    assert out["state"] == "refused_uncited" and out["text"] is None and out["results"] == []


def test_a_reply_that_is_not_json_is_asked_again_and_the_budget_ends_the_chat():
    ask, _ = _script("hello", "still hello", "again", "and again")
    out = agent_chat.answer("q", fetch=_fetch_one, ask=ask)
    assert out["state"] == "budget_exhausted" and out["lookups"] == []


def test_the_budget_limits_the_lookups_the_model_can_run():
    ask, _ = _script(*[json.dumps({"action": "fetch", "query": f"q{i}"}) for i in range(10)])
    out = agent_chat.answer("q", fetch=_fetch_one, ask=ask)
    assert out["state"] == "budget_exhausted" and len(out["lookups"]) == agent_chat.MAX_STEPS


def test_a_failing_model_is_reported_and_never_shown_as_an_answer():
    def broken(prompt):
        raise RuntimeError("no model")

    out = agent_chat.answer("q", fetch=_fetch_one, ask=broken)
    assert out["state"] == "model_error" and out["text"] is None


def test_with_no_model_the_raw_results_are_shown_and_no_answer_is_written():
    out = agent_chat.answer("boiler", fetch=_fetch_one, ask=None)
    assert out["state"] == "no_model" and out["text"] is None
    assert out["results"][0]["source_id"] == "doc-1" and out["lookups"] == [{"query": "boiler", "filters": None}]
