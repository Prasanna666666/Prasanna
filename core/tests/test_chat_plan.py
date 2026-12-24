"""The chat's lookup plan: an accepted plan gives each source its own query; any failed check rejects the whole plan and falls back to the
owner's question for every permitted source."""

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
        ('{"lookups": []}', "bad_count"),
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
    assert not plan.proposed and plan.reason == reason
    assert plan.queries == dict.fromkeys(PERMITTED, QUESTION)


BOTH = ("mail_search", "document_lookup")


def test_a_valid_tool_request_is_accepted_with_its_narrowing_arguments():
    mail = {"tool": "mail_search", "words": ["Boiler", "invoice"], "sender": "Amy", "since": "2026-03-01", "until": "2026-03-31"}
    text = json.dumps({"requests": [mail, {"tool": "document_lookup", "words": ["boiler"]}]})
    first, second = chat_plan.validate_requests(text, BOTH)
    assert first == chat_plan.ToolRequest("mail_search", ("boiler", "invoice"), "amy", "2026-03-01", "2026-03-31")
    assert second == chat_plan.ToolRequest("document_lookup", ("boiler",))


def _one(**change):
    return json.dumps({"requests": [{"tool": "mail_search", "words": ["boiler"]} | change]})


@pytest.mark.parametrize(
    "text",
    [
        "Sure! " + _one(),
        _one(tool="mail_send"),
        _one(words=[]),
        _one(words=["a"] * 7),
        _one(words=["from:amy"]),
        _one(words=["two words"]),
        _one(words=["-boiler"]),
        _one(words=["OR"]),
        _one(words="boiler"),
        _one(to="x@example.invalid"),
        _one(since="2026-13-40"),
        _one(sender="amy OR zed"),
        json.dumps({"requests": [{"tool": "document_lookup", "words": ["a"], "sender": "amy"}]}),
        json.dumps({"requests": [{"tool": "mail_search", "words": ["a"]}] * 2}),
        json.dumps({"requests": [], "note": "x"}),
        "{}",
        "",
    ],
)
def test_a_request_that_fails_any_check_is_rejected_whole(text):
    assert chat_plan.validate_requests(text, BOTH) == ()


def test_a_tool_that_was_not_offered_is_refused_and_not_listed():
    assert chat_plan.validate_requests(_one(), ("document_lookup",)) == ()
    assert "mail_search" not in chat_plan.catalogue(("document_lookup",)) and "document_lookup" in chat_plan.catalogue(("document_lookup",))
