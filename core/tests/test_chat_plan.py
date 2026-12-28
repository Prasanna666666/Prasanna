"""The chat's lookup plan: the model selects only needed sources; an empty plan means no retrieval, and invalid plans fail closed."""

from __future__ import annotations

import json

import pytest

from atlas_core import chat_plan

PERMITTED = frozenset({"documents", "mail", "photos"})
QUESTION = "what did the boiler repair cost?"


def _plan(*lookups):
    return json.dumps({"lookups": [{"source": s, "query": q} for s, q in lookups]})


def test_an_accepted_plan_contains_only_the_sources_selected_by_the_model():
    plan = chat_plan.validate(_plan(("documents", "boiler repair invoice"), ("mail", "  boiler engineer  ")), PERMITTED, QUESTION)
    assert plan.proposed and plan.reason == "accepted"
    assert plan.queries == {"documents": "boiler repair invoice", "mail": "boiler engineer"}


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
        (_plan(("documents", "   ")), "bad_query"),
        (_plan(("documents", "x" * (chat_plan.MAX_QUERY_CHARS + 1))), "bad_query"),
        (_plan(("documents", "boiler\nrm -rf")), "bad_query"),
    ],
)
def test_empty_plan_is_valid_and_invalid_plans_fail_closed(text, reason):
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


def test_a_question_about_several_things_keeps_every_lookup_of_a_source():
    plan = chat_plan.validate(_plan(("documents", "boiler | cost"), ("documents", "lease"), ("documents", "lease")), PERMITTED, QUESTION)
    assert plan.proposed and plan.queries == {"documents": chat_plan.BETWEEN.join(("boiler cost", "lease"))}


def test_a_greeting_reply_without_the_empty_list_is_accepted_and_reads_nothing():
    plan = chat_plan.validate('```json\n{"reply": "Hello there!"}\n```', PERMITTED, "Hi")
    assert plan.proposed and plan.queries == {} and plan.reply == "Hello there!"
