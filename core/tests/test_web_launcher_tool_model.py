"""CHAT-01: the Core planning route accepts only allowed source names, never source passages."""

from __future__ import annotations

import pytest

import atlas_core_link



QUESTION = "What do the zanzibar papers say?"
PLANNED = "The local model planned one read-only lookup for each source"


class Planning(RunScripted):
    """The scripted runtime, answering a planning call with `plan` as its raw text and keeping what the planner was shown."""

    def __init__(self, scripts, plan):
        super().__init__(scripts)
        self.plan, self.planned = plan, []

    def complete(self, model_id, context, max_context, should_stop=lambda: False, max_new_tokens=None):
        if context.purpose == "plan":
            self.planned.append((build_prompt(context), context.passages))
            return ModelAnswer(self.plan)
        return super().complete(model_id, context, max_context, should_stop, max_new_tokens)


def test_the_core_planning_route_returns_only_the_sources_the_model_chose(planner):
    world, link = planner
    world.runtime.plan = '{"lookups": [{"source": "mail", "query": "rent increase"}]}'
    body = {"question": "Did the landlord write about the rent?", "sources": ["mail", "documents"]}
    reply = link.post(atlas_core_link.CHAT_PLAN, body)
    assert reply == {
        "status": "planned",
        "reason": "accepted",
        "lookups": [{"source": "mail", "query": "rent increase"}],
    }
    assert world.runtime.planned[0][1] == ()  # no passage reaches the planner


@pytest.mark.parametrize(
    ("plan", "reason"),
    [("search everything", "not_a_plan"), ('{"lookups": [{"source": "finance", "query": "rent"}]}', "source_not_permitted")],
)
def test_the_core_planning_route_reports_an_unaccepted_plan(planner, plan, reason):
    world, link = planner
    world.runtime.plan = plan
    reply = link.post(atlas_core_link.CHAT_PLAN, {"question": "What is the rent?", "sources": ["mail"]})
    assert reply == {"status": "not_planned", "reason": reason, "lookups": []}


@pytest.mark.parametrize(
    "body",
    [{"question": "q", "sources": []}, {"question": "q", "sources": ["finance"]}, {"question": "q", "sources": ["mail"], "text": "private"}],
)
def test_the_core_planning_route_takes_no_source_content_and_no_other_source(planner, body):
    world, link = planner
    assert link.post(atlas_core_link.CHAT_PLAN, body) is None and world.runtime.planned == []


def test_the_core_planning_route_plans_a_public_lookup_for_a_research_ask(planner):
    world, link = planner
    world.runtime.plan = '{"lookups": [{"source": "web", "query": "boiler fee"}]}'
    body = {"question": "What is the usual boiler fee?", "sources": ["documents", "mail", "web"]}
    reply = link.post(atlas_core_link.CHAT_PLAN, body)
    assert reply["status"] == "planned" and {"source": "web", "query": "boiler fee"} in reply["lookups"]
    ((prompt_text, passages),) = world.runtime.planned
    assert passages == () and "Sources the owner allows: documents, mail, web" in prompt_text
