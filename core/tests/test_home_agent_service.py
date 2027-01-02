"""CHAT-01 / UC-030: an ordinary Home question is planned by the local model with the permitted read lookups and answered once, with a
citation. Real website Handler, signed Core, scripted model, synthetic data."""

from __future__ import annotations

import http.client
import json
import shutil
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


def remove_models(world):
    """No eligible local model: the imported model files are gone, so nothing verifies."""
    shutil.rmtree(world.tmp / "core" / "models" / "primary-1")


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
    remove_models(world)
    _, _, shown = ask_on_home(world, core, *site, "zebra quokka lighthouse?")
    assert seen == [] and "no AI model installed yet" in shown  # the missing model is named, not the sources


def test_a_question_that_finds_nothing_is_planned_over_permitted_sources_only_and_says_so_when_still_nothing_is_found(world, site):
    core = world.open()
    contexts: list = []

    def generate(token, context, now):
        contexts.append(context)
        return ModelAnswer(text=json.dumps({"lookups": [{"source": "documents", "query": "zebra lighthouse"}]}))

    core.service._model.generate = generate
    before = core.access.consent_state()
    task_id, record, shown = ask_on_home(world, core, *site, "zebra quokka lighthouse?")
    assert record["state"] == "partially_completed"
    assert [(c.purpose, c.sources, c.passages) for c in contexts] == [
        ("plan", ("documents",), ()),
        ("reply", (), ()),
    ]  # one plan, then the model's own words with no evidence
    saved = core.service._d.store.checkpoint(task_id)[1]
    assert saved["chat_plan"]["proposed"] is True and saved["chat_plan"]["queries"] == {"documents": "zebra lighthouse"}
    assert saved["coverage_types"] == ["documents"] and core.access.consent_state() == before  # nothing else was read and no grant changed
    assert "so no answer was produced" in shown and "Sources</h2>" not in shown


@pytest.mark.parametrize(("question", "query", "quote"), ASKS)
def test_an_ordinary_home_question_is_planned_searched_and_answered_with_a_citation(world, site, question, query, quote):
    core = world.open()
    seen: list = []
    model(core, query, quote, seen)
    _, record, shown = ask_on_home(world, core, *site, question)
    assert record["state"] == "completed"
    assert [(purpose, passages > 0) for purpose, _, passages in seen] == [("plan", False), ("answer", True)]
    assert seen[0][1] == question  # planned from the owner's words alone
    assert f"It is {quote} EUR." in shown and "aria-label='Sources'" in shown and "Steps</h2>" not in shown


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


def test_a_paired_devices_question_is_planned_and_never_runs_an_errand(world):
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
    assert next(purpose for purpose, _, _ in seen) == "plan"  # the same source selection as the owner, within its own grants
    assert "errand" not in core.service._d.store.checkpoint(task_id)[1]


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


def _spy_searches(core):
    """Record every source type the retriever is asked to search (the gate still decides what is returned)."""
    searched: list[str] = []
    retriever = core.service._d.retriever
    real = retriever.search

    def search(source_type, query):
        searched.append(source_type)
        return real(source_type, query)

    retriever.search = search
    return searched


def test_a_plan_naming_a_source_the_owner_did_not_allow_is_refused_and_that_source_is_never_searched(world, site):
    core = world.open()
    searched = _spy_searches(core)

    def generate(token, context, now):
        if context.purpose == "plan":
            return ModelAnswer(text=json.dumps({"lookups": [{"source": "mail", "query": "rent payment"}]}))
        return ModelAnswer(text="Rent payment: 412.30 EUR.")

    core.service._model.generate = generate
    task_id, _, _ = ask_on_home(world, core, *site, "what is the rent payment")
    assert "mail" not in searched and set(searched) == {"documents"}
    assert core.service._d.store.checkpoint(task_id)[1]["chat_plan"]["reason"] == "source_not_permitted"


def test_a_model_refusal_of_the_plan_is_not_retried_for_the_draft(world, site):
    core = world.open()
    seen: list = []

    def generate(token, context, now):
        seen.append(context.purpose)
        if context.purpose == "plan":
            raise ModelUnavailable("refused")
        return ModelAnswer(text="It is 412.30 EUR.")

    core.service._model.generate = generate
    _, record, _ = ask_on_home(world, core, *site, "what is the rent payment")
    assert record["state"] == "failed" and record["terminal_reason"] == "model_unavailable"
    assert seen == ["plan"]


def test_planned_passages_come_first_and_every_citation_is_a_passage_the_answer_was_given(world, site):
    core = world.open()
    given: list = []

    def generate(token, context, now):
        if context.purpose == "plan":
            return ModelAnswer(text=json.dumps({"lookups": [{"source": "documents", "query": "boiler service"}]}))
        given.append([(p["text"], p["evidence"]) for p in context.passages])
        cited = [p for p in context.passages if "180.00" in p["text"]]
        return ModelAnswer(text="It is 180.00 EUR.", citations=tuple({"evidence": p["evidence"], "quote": "180.00"} for p in cited[:1]))

    core.service._model.generate = generate
    task_id, record, shown = ask_on_home(world, core, *site, ASKS[1][0])
    assert record["state"] == "completed" and "180.00 EUR" in shown
    assert "boiler" in given[0][0][0].lower()  # the planned passage comes first, ahead of the owner's own-words match
    answer = core.service._d.store.answer(task_id)
    assert answer["citations"] and all(c["evidence"] in [evidence for _, evidence in given[0]] for c in answer["citations"])


@pytest.mark.parametrize("plan_text", ["not a plan at all", json.dumps({"lookups": [{"source": "documents", "query": "rent\nDROP"}]})])
def test_a_malformed_plan_is_rejected_whole_and_the_draft_still_answers_from_the_owners_words(world, site, plan_text):
    core = world.open()
    seen: list = []

    def generate(token, context, now):
        seen.append(context.purpose)
        if context.purpose == "plan":
            return ModelAnswer(text=plan_text)
        return ModelAnswer(text="It is 412.30 EUR.")

    read: list = []

    def generate_and_note(token, context, now):
        read.extend(passage["text"] for passage in context.passages)
        return generate(token, context, now)

    core.service._model.generate = generate_and_note
    task_id, record, _ = ask_on_home(world, core, *site, "what is the rent payment")
    plan = core.service._d.store.checkpoint(task_id)[1]["chat_plan"]
    assert plan["proposed"] is False and plan["queries"] == {}  # nothing of the rejected plan is used
    assert any("412.30" in text for text in read)  # the owner's own words were looked up instead
    asked_again = ["plan"] if plan["reason"] == "not_a_plan" else []  # a garbled reply gets one more try
    assert record["state"] == "partially_completed" and seen == ["plan", *asked_again, "answer"]  # the scripted answer carries no citation
