"""CHAT-01 / UC-030: an ordinary Home question is planned by the local model with the permitted read lookups and answered once, with a
citation. Real website Handler, signed Core, scripted model, synthetic data."""

from __future__ import annotations

import http.client
import json
import sys
import threading
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
from test_agent_run import AgentWorld

from atlas_core.gate import ModelAnswer, ModelUnavailable

# each question's words find only a document without the figure: the model's planned lookup finds the one that answers it
NEARBY = {"flat.txt": "The flat inventory lists two chairs.", "heating.txt": "The heating engineer visits on Mondays."}
ASKS = [
    ("How much am I shelling out for the flat each month?", "rent payment", "412.30"),
    ("What did the heating engineer want for looking after it?", "boiler service", "180.00"),
]


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    for name, text in NEARBY.items():
        (w.docs / name).write_text(text)
    yield w
    w.close()


def model(core, query, quote, seen):
    """The scripted model: a lookup plan for the planning call, a cited answer from the passage that holds the figure."""

    def generate(token, context, now):
        seen.append((context.purpose, context.question, len(context.passages)))
        if context.purpose == "plan":
            return ModelAnswer(text=json.dumps({"lookups": [{"source": "documents", "query": query}]}))
        cited = [p for p in context.passages if quote in p["text"]]
        text = f"It is {quote} EUR." if cited else "Not found."
        return ModelAnswer(text=text, citations=tuple({"evidence": p["evidence"], "quote": quote} for p in cited[:1]))

    core.service._model.generate = generate


@pytest.fixture
def site(world, tmp_path):
    root = tmp_path / "site-docs"
    root.mkdir()
    web = atlas_web.Site(root, save_topics=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Bound", (atlas_web.Handler,), {"site": web}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield web, server.server_address[1]
    server.shutdown()
    server.server_close()


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request(method, path, body, {"Host": "127.0.0.1", **(headers or {})})
    reply = conn.getresponse()
    return reply, reply.read().decode()


def ask_on_home(world, core, web, port, question):
    """Sign in, post the Home box as the browser does, run the task, and return the page the owner lands on."""
    web.core_link = atlas_core_link.CoreLink(world.client())
    cookie = {"Cookie": request(port, "GET", f"/?token={web.token}")[0].headers["Set-Cookie"].split(";")[0]}
    reply, text = request(
        port,
        "POST",
        "/chat",
        urllib.parse.urlencode({"q": question}),
        {**cookie, "Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://127.0.0.1:{port}"},
    )
    assert reply.status == 303, text
    where = reply.headers["Location"]
    task_id = urllib.parse.parse_qs(urllib.parse.urlsplit(where).query)["task"][0]
    record = core.service.run(task_id)
    return task_id, record, request(port, "GET", where, headers=cookie)[1]


def test_a_question_that_finds_nothing_calls_no_model(world, site):
    core = world.open()
    seen: list = []
    model(core, "rent payment", "412.30", seen)
    _, _, shown = ask_on_home(world, core, *site, "zebra quokka lighthouse?")
    assert seen == [] and "so no answer was produced" in shown


@pytest.mark.parametrize(("question", "query", "quote"), ASKS)
def test_an_ordinary_home_question_is_planned_searched_and_answered_with_a_citation(world, site, question, query, quote):
    core = world.open()
    seen: list = []
    model(core, query, quote, seen)
    _, record, shown = ask_on_home(world, core, *site, question)
    assert record["state"] == "completed"
    assert [(purpose, passages > 0) for purpose, _, passages in seen] == [("plan", False), ("answer", True)]
    assert seen[0][1] == question  # planned from the owner's words alone
    assert f"It is {quote} EUR." in shown and "Sources</h2>" in shown and "Steps</h2>" not in shown


def test_a_changed_document_is_what_the_next_answer_reads(world, site):
    (world.docs / "rent.txt").write_text("The rent payment is 455.00 EUR, due 2027-02-05.")
    core = world.open()
    model(core, "rent payment", "455.00", [])
    _, record, shown = ask_on_home(world, core, *site, ASKS[0][0])
    assert record["state"] == "completed" and "455.00" in shown and "412.30" not in shown


def test_without_a_model_only_the_questions_own_words_are_searched_and_the_page_says_so(world, site):
    core = world.open()

    def absent(token, context, now):
        raise ModelUnavailable("no model")

    core.service._model.generate = absent
    task_id, record, shown = ask_on_home(world, core, *site, "what is the rent payment")
    assert record["state"] == "failed" and record["terminal_reason"] == "model_unavailable"
    assert core.service._d.store.checkpoint(task_id)[1]["chat_plan"]["proposed"] is False
    assert "No model is installed, so no answer was written." in shown and "412.30" in shown


def test_a_paired_devices_question_is_not_planned(world):
    core = world.open()
    seen: list = []
    model(core, "rent payment", "412.30", seen)
    body = {
        "objective": "what is the rent payment",
        "source_scope": ["documents"],
        "budget": {"max_seconds": 60, "max_retries": 0},
        "idempotency_key": "device-ask-0001",
    }
    task_id = world.device().post_json("/v1/tasks", body)["task_id"]
    core.service.run(task_id)
    assert "plan" not in [purpose for purpose, _, _ in seen]


def test_the_model_cannot_plan_a_source_the_owner_did_not_allow(world, site):
    core = world.open()

    def generate(token, context, now):
        if context.purpose == "plan":
            return ModelAnswer(text=json.dumps({"lookups": [{"source": "mail", "query": "rent payment"}]}))
        return ModelAnswer(text="Rent payment: 412.30 EUR.")

    core.service._model.generate = generate
    task_id, _, _ = ask_on_home(world, core, *site, "what is the rent payment")
    plan = core.service._d.store.checkpoint(task_id)[1]["chat_plan"]
    assert plan["proposed"] is False and plan["reason"] == "source_not_permitted"
