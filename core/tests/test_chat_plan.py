"""The chat's lookup plan: the model selects only needed sources; an empty plan means no retrieval, and invalid plans fail closed."""

from __future__ import annotations

import json

import pytest

from atlas_core import chat_plan

PERMITTED = frozenset({"documents", "mail", "photos"})
QUESTION = "what did the boiler repair cost?"


def _plan(*lookups):
    return json.dumps({"lookups": [{"source": s, "query": q} for s, q in lookups]})


def test_an_accepted_plan_gives_each_source_its_own_query_and_the_rest_the_question():
    plan = chat_plan.validate(_plan(("documents", "boiler repair invoice"), ("mail", "  boiler engineer  ")), PERMITTED, QUESTION)
    assert plan.proposed and plan.reason == "accepted"
    assert plan.queries == {"documents": "boiler repair invoice", "mail": "boiler engineer", "photos": QUESTION}


def test_a_plan_wrapped_in_chatter_is_still_read():
    text = "Here is my plan: " + _plan(("documents", "boiler")) + " Thanks."
    assert chat_plan.validate(text, PERMITTED, QUESTION).proposed


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("no json at all", "not_a_plan"),
        ('{"lookups": "documents"}', "not_a_plan"),
        ('{"lookups": []}', "accepted"),
        (json.dumps({"lookups": [{"source": "documents", "query": "a"}] * (chat_plan.MAX_LOOKUPS + 1)}), "bad_count"),
        ('{"lookups": [{"source": "documents"}]}', "bad_entry"),
        ('{"lookups": [{"source": "documents", "query": "a", "filter": 1}]}', "bad_entry"),
        (_plan(("bank", "x")), "source_not_permitted"),
        (_plan(("documents", "a"), ("documents", "b")), "duplicate_source"),
        (_plan(("documents", "   ")), "bad_query"),
        (_plan(("documents", "x" * (chat_plan.MAX_QUERY_CHARS + 1))), "bad_query"),
        (_plan(("documents", "boiler\nrm -rf")), "bad_query"),
    ],
)
def test_every_failed_check_rejects_the_whole_plan_and_uses_the_question(text, reason):
    plan = chat_plan.validate(text, PERMITTED, QUESTION)
    assert plan.reason == reason
    if reason == "accepted":
        assert plan.proposed and plan.queries == {}
    else:
        assert not plan.proposed and plan.queries == {}


@pytest.mark.parametrize(
    ("query", "words"),
    [
        ("Boiler invoice", ("boiler", "invoice")),
        ("from:amy OR subject:boiler", ("from", "amy", "subject", "boiler")),
        ("boiler AND not invoice", ("boiler", "invoice")),
        ("a b boiler", ("boiler",)),
        ("boiler boiler boiler", ("boiler",)),
        ('-boiler "quoted phrase"', ("boiler", "quoted", "phrase")),
        ("one two three four five six seven eight", ("one", "two", "three", "four", "five", "six")),
    ],
)
def test_a_planned_query_becomes_plain_search_words_only(query, words):
    assert chat_plan.search_words(query) == words


def test_the_retired_request_shape_is_no_longer_a_plan():
    text = json.dumps({"requests": [{"tool": "mail_search", "words": ["boiler"]}]})
    plan = chat_plan.validate(text, PERMITTED, QUESTION)
    assert not plan.proposed and plan.reason == "not_a_plan"
