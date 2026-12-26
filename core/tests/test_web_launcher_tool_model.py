"""CHAT-01 / MAIL-09: the launched website chooses the connected Gmail lookup with the installed local model, and uses the fixed rules without one.

The website is `atlas_web.main` in a real process with a real Core over its signed socket. Google and Gmail are FAKES inside the website process;
the model is the Core's SCRIPTED runtime. No real model or provider is used."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import atlas_core_link
import atlas_mail_gmail_web as gmail_web
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from test_operations_api import OpsWorld
from test_web_launcher_drafts import launched
from test_web_launcher_mail import fakes, mail_asked, sign_in  # noqa: F401 - the fixture and the owner's sign-in steps

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.mlx_runtime import PLAN_INSTRUCTIONS

QUESTION = "What do the zanzibar papers say?"
PLANNED = "The local model planned one read-only lookup for each source"


def test_the_launched_website_lets_the_installed_model_choose_the_gmail_lookup(fakes):  # noqa: F811
    tmp_path, security, setup = fakes
    world = OpsWorld(tmp_path)
    world.clients.register(atlas_core_link.WEBSITE_CLIENT, world.key.public_key(), owner=True)
    world.clock.now = datetime.now(UTC)
    core = world.build()
    core.start()
    key = tmp_path / "website.key"
    key.write_bytes(world.key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    key.chmod(0o600)
    world.runtime.current = "choose"
    # the model words its own search: "certificates" is not a word of the question
    planned = json.dumps({"lookups": [{"source": "mail", "query": "papers certificates"}]})
    world.runtime.scripts["choose"] = {"mode": "honest_all", "lang": "en", "answer": planned, "quotes": ["unused"]}
    try:
        with launched(tmp_path, security, setup, ("--core-socket", str(world.sock), "--core-key", str(key))) as (call, _docs):
            sign_in(call)
            assert mail_asked(tmp_path) == []
            page = call("POST", "/chat", {"q": QUESTION, "also_gmail": "1"})[1]
            assert PLANNED in page and "certificates" in page and "Fallback: fixed search rules" not in page
            assert any("certificates" in path for path in mail_asked(tmp_path))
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


def test_without_an_installed_model_nothing_is_set_and_a_reply_that_is_no_plan_plans_nothing():
    assert gmail_web.local_tool_model(None) is None
    assert gmail_web.local_tool_model(Link([])) is None
    model = [{"model_id": "m", "role": "primary", "runtime": "mlx"}]
    for reply in (None, {"state": "not_planned", "lookups": []}, {"state": "model_unavailable", "lookups": []}):
        link = Link(model, reply)
        assert gmail_web.local_tool_model(link)(QUESTION, prompt("mail, documents")) == ""
        assert link.sent == [(gmail_web.CHAT_PLAN, {"question": QUESTION, "sources": ["mail", "documents"]})]
    planned = {"state": "planned", "lookups": [{"source": "mail", "words": ["zanzibar", "papers"]}, {"source": "documents", "words": []}]}
    assert gmail_web.local_tool_model(Link(model, planned))(QUESTION, prompt("mail")) == json.dumps(
        {"lookups": [{"source": "mail", "query": "zanzibar papers"}]}
    )


def test_the_core_plans_over_names_only_and_refuses_everyone_but_the_owner(tmp_path):
    world = OpsWorld(tmp_path)
    world.clients.register(atlas_core_link.WEBSITE_CLIENT, world.key.public_key(), owner=True)
    core = world.build()
    try:
        ask = lambda sources: core._chat_plan({"question": "Find the boiler papers", "sources": sources}, lambda: True)  # noqa: E731
        seen = []
        world.runtime.current = "plan"
        world.runtime.scripts["plan"] = {"mode": "abstain", "lang": "en", "answer": "no plan here", "quotes": ["x"]}
        original = world.runtime.complete
        world.runtime.complete = lambda *a, **k: seen.append(a[1]) or original(*a, **k)
        assert ask(["mail"]) == {"state": "not_planned", "lookups": []}
        ((context),) = seen
        assert context.purpose == "plan" and context.passages == () and context.sources == ("mail",)
        world.runtime.scripts["plan"]["answer"] = json.dumps({"lookups": [{"source": "finance", "query": "balance"}]})
        assert ask(["mail"]) == {"state": "not_planned", "lookups": []}  # a source the Ask did not name rejects the whole plan
        world.runtime.scripts["plan"]["answer"] = json.dumps({"lookups": [{"source": "mail", "query": "boiler invoice"}]})
        assert ask(["mail", "documents"])["lookups"] == [
            {"source": "mail", "words": ["boiler", "invoice"]},
            {"source": "documents", "words": ["find", "the", "boiler", "papers"]},
        ]
        body = json.dumps({"question": "Find the boiler papers", "sources": ["mail"]}).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", "/v1/chat/plan", body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", "/v1/chat/plan", headers, body)).status == 403
    finally:
        world.close()
