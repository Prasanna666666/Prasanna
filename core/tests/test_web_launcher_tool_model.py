"""CHAT-01 / MAIL-09: the launched website chooses the connected Gmail lookup with the installed local model, and uses the fixed rules without one.

The website is `atlas_web.main` in a real process with a real Core over its signed socket. Google and Gmail are FAKES inside the website process;
the model is the Core's SCRIPTED runtime. No real model or provider is used."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import atlas_core_link
import atlas_mail_gmail_web as gmail_web
import pytest
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from test_client import RunScripted
from test_operations_api import OpsWorld
from test_web_launcher_drafts import launched
from test_web_launcher_mail import fakes, mail_asked, sign_in  # noqa: F401 - the fixture and the owner's sign-in steps

from atlas_core.gate import ModelAnswer
from atlas_core.mlx_runtime import PLAN_INSTRUCTIONS, build_prompt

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


def test_the_launched_website_lets_the_installed_model_choose_the_gmail_lookup(fakes):  # noqa: F811
    tmp_path, security, setup = fakes
    world = OpsWorld(tmp_path)
    world.clients.register(atlas_core_link.WEBSITE_CLIENT, world.key.public_key(), owner=True)
    world.clock.now = datetime.now(UTC)
    world.runtime = Planning(world.runtime.scripts, '{"lookups": [{"source": "mail", "query": "papers"}]}')
    core = world.build()
    core.start()
    key = tmp_path / "website.key"
    key.write_bytes(world.key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    key.chmod(0o600)
    world.runtime.current = "choose"
    world.runtime.scripts["choose"] = {"mode": "honest_all", "lang": "en", "answer": "papers", "quotes": ["papers"]}
    try:
        with launched(tmp_path, security, setup, ("--core-socket", str(world.sock), "--core-key", str(key))) as (call, _docs):
            sign_in(call)
            assert mail_asked(tmp_path) == []
            page = call("POST", "/chat", {"q": QUESTION, "also_gmail": "1"})[1]
            assert PLANNED in page and "Sent to Gmail: papers</p>" in page and "Fallback: fixed search rules" not in page
            assert any("/messages?q=papers&" in path for path in mail_asked(tmp_path))
            ((prompt_text, passages),) = world.runtime.planned
            assert passages == () and prompt_text.startswith(PLAN_INSTRUCTIONS) and "Sources the owner allows: mail" in prompt_text
    finally:
        world.close()


class Link:
    def __init__(self, eligible, reply=None):
        self.eligible, self.reply, self.sent = eligible, reply, []

    def fetch(self, path):
        assert path == gmail_web.MODEL_CHOICE
        return {"choice": "auto", "eligible": self.eligible}

    def post(self, path, body):
        self.sent.append((path, body))
        return self.reply


def prompt(names):
    return f"{PLAN_INSTRUCTIONS}\n\nSources the owner allows: {names}\n\nQUESTION: {QUESTION}\n\nJSON:"


MODEL = [{"model_id": "m", "role": "primary", "runtime": "mlx"}]


def test_without_an_installed_model_nothing_is_set_and_an_unmatched_quote_plans_nothing():
    assert gmail_web.local_tool_model(None) is None
    assert gmail_web.local_tool_model(Link([])) is None
    # A reply of the picked-text shape, quoting words nobody planned, is not a plan: nothing is looked up.
    invented = Link(MODEL, {"status": "verified_quotes", "quotes": ["lookup in mail: password", "search everything"]})
    choose = gmail_web.local_tool_model(invented)
    assert choose is not None and choose(QUESTION, prompt("mail")) == ""
    ((_, body),) = invented.sent
    assert body == {"question": QUESTION, "sources": ["mail"]}


@pytest.mark.parametrize("question", ["?!", "is it"])
def test_a_question_with_no_word_to_look_up_plans_nothing(question):
    link = Link([{"model_id": "m"}])
    assert gmail_web.local_tool_model(link)(question, prompt("mail")) == "" and link.sent == []


def test_the_planner_sends_only_the_question_and_source_names_and_returns_the_accepted_lookups():
    lookups = [{"source": "documents", "query": "zanzibar papers"}, {"source": "mail", "query": "zanzibar"}]
    link = Link(MODEL, {"status": "planned", "reason": "accepted", "lookups": lookups})
    assert json.loads(gmail_web.local_tool_model(link)(QUESTION, prompt("mail, documents"))) == {"lookups": lookups}
    assert link.sent == [(gmail_web.CHAT_PLAN, {"question": QUESTION, "sources": ["mail", "documents"]})]


@pytest.mark.parametrize("reply", [None, {"status": "not_planned", "reason": "not_a_plan", "lookups": []}])
def test_a_refused_or_unaccepted_plan_plans_nothing(reply):
    assert gmail_web.local_tool_model(Link(MODEL, reply))(QUESTION, prompt("mail")) == ""


@pytest.fixture
def planner(tmp_path):
    world = OpsWorld(tmp_path)
    world.runtime = Planning(world.runtime.scripts, "")
    world.clients.register(atlas_core_link.WEBSITE_CLIENT, world.key.public_key(), owner=True)
    world.clock.now = datetime.now(UTC)
    core = world.build()
    core.start()
    key = tmp_path / "website.key"
    key.write_bytes(world.key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    key.chmod(0o600)
    try:
        yield world, atlas_core_link.connect(world.sock, key)
    finally:
        world.close()


def test_the_core_planning_route_returns_one_checked_query_per_permitted_source(planner):
    world, link = planner
    world.runtime.plan = '{"lookups": [{"source": "mail", "query": "rent increase"}]}'
    body = {"question": "Did the landlord write about the rent?", "sources": ["mail", "documents"]}
    reply = link.post(atlas_core_link.CHAT_PLAN, body)
    assert reply == {
        "status": "planned",
        "reason": "accepted",
        "lookups": [{"source": "mail", "query": "rent increase"}, {"source": "documents", "query": body["question"]}],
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
