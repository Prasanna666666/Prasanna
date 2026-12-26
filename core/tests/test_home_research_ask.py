"""PRD-Q05: one opted-in research Ask. The local model plans the lookups from the question alone, only words of the question reach the public
search, and one cited answer covers documents, mail and the public page, with dates, repeats, differing figures, coverage and what was unavailable.

Real website Handler on a signed Core; scripted model, synthetic documents, a stand-in public search and mail lookup. No real service."""

from __future__ import annotations

import json
import sys
import threading
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_home_web
import atlas_web
from test_agent_run import AgentWorld
from test_home_agent_service import request

from atlas_core.gate import ModelAnswer

QUESTION = "What is the boiler service fee for my Harbour flat?"
DOC = "The boiler service fee is 90 EUR a year."
PAGE = "Boiler service fee guide.\nThe boiler service fee is 120 EUR a year.\nThe boiler service fee is 90 EUR a year."
PLAN = {"lookups": [{"source": "documents", "query": "boiler service fee"}, {"source": "web", "query": "boiler service fee"}]}


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    for fixture in w.docs.iterdir():
        fixture.unlink()
    (w.docs / "flat.txt").write_text(DOC)
    yield w
    w.close()


@pytest.fixture
def site(world):
    """The real website Handler over the same synthetic documents folder."""
    web = atlas_web.Site(world.docs, save_topics=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Bound", (atlas_web.Handler,), {"site": web}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield web, server.server_address[1]
    server.shutdown()
    server.server_close()


def _setup(world, site, *, plan=PLAN, published="2026-11-02", down=False):
    core = world.open()
    handler, port = site
    handler.core_link = atlas_core_link.CoreLink(world.client())
    cookie = {"Cookie": request(port, "GET", f"/?token={handler.token}")[0].headers["Set-Cookie"].split(";")[0]}
    headers = {**cookie, "Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://127.0.0.1:{port}"}

    def call(path, form=None):
        if form is None:
            reply, text = request(port, "GET", path, headers=cookie)
        else:
            reply, text = request(port, "POST", path, urllib.parse.urlencode(form), headers)
        return reply.status, text, reply.headers.get("Location", "")

    sent: list[str] = []
    asked: list[str] = []
    model_saw: list[str] = []

    def look(query):
        sent.append(query)
        if down:
            return {"code": "network_unavailable", "message": "The search service did not answer."}
        page = {"text": PAGE, "domain": "example.invalid", "retrieved_at": "2026-12-26T10:00:00Z", "truncated": False}
        return {"result": page | ({"published_at": published} if published else {})}

    handler.core_link.public_lookup = look

    def tool_model(question, prompt):
        asked.append(prompt)
        return json.dumps(plan)

    handler.tool_model = None if plan is None else tool_model

    def generate(context, *args, **kwargs):  # the picked-text route's model call
        text = "\n".join(p["text"] for p in context.passages)
        model_saw.append(text)
        first = context.passages[0]["evidence"]
        quotes = [line for line in text.splitlines() if "EUR" in line]
        return ModelAnswer(text=" ".join(quotes), citations=tuple({"evidence": first, "quote": q} for q in quotes))

    core.gateway.generate = generate
    return call, sent, asked, model_saw


def _ask(call, **extra):
    status, body, _ = call("/chat", {"q": QUESTION, "also_web": "1", **extra})
    assert status == 200, body
    return body


def test_one_cited_answer_over_documents_and_the_dated_public_page(world, site):
    call, sent, asked, model_saw = _setup(world, site)
    page = _ask(call)
    assert sent == ["boiler service fee"]  # only the planned words, all of them words of the question; nothing from the document
    assert len(asked) == 1 and "documents, web" in asked[0] and "90 EUR" not in asked[0]  # planned from the question alone
    assert "Documents: boiler service fee" in page and "Public web: boiler service fee" in page  # the plan
    assert "published 2026-11-02, read 2026-12-26T10:00:00Z" in page and "Public web, unverified: example.invalid" in page
    assert "120 EUR" in page and "flat.txt" in page  # one answer, both sources named
    assert model_saw[0].count(DOC) == 1 and "also in Public web" in page  # the repeated line is sent once and names both
    assert "Possible conflict" in page and "does not choose" in page
    assert "Uncertain: coverage is partial or unavailable for Public web" in page
    assert "class='results'" not in page  # cited lines, not raw result snippets


def test_words_the_model_adds_are_never_sent_to_the_public_search(world, site):
    plan = {"lookups": [{"source": "web", "query": "boiler fee secretaccount 4411"}]}
    call, sent, _, _ = _setup(world, site, plan=plan)
    _ask(call)
    assert sent == ["boiler fee"]


@pytest.mark.parametrize("plan", [None, {"lookups": [{"source": "documents", "query": "boiler"}]}, {"lookups": "no"}])
def test_without_a_planned_public_lookup_the_question_is_not_sent(world, site, plan):
    call, sent, _, _ = _setup(world, site, plan=plan)
    page = _ask(call)
    assert sent == [] and "your question is not sent as it is" in page and "flat.txt" in page


def test_an_unavailable_public_search_and_an_undated_page_are_said_plainly(world, site):
    call, _, _, _ = _setup(world, site, down=True)
    page = _ask(call)
    assert "Public web: unavailable: The search service did not answer." in page and "90 EUR" in page and "120 EUR" not in page
    assert "Possible conflict" not in page


def test_an_undated_page_says_so(world, site):
    call, _, _, _ = _setup(world, site, published=None)
    assert "no publication date reported" in _ask(call)


def test_the_tick_is_offered_unticked_only_while_the_internet_is_on(world, site):
    assert "checked" not in atlas_home_web.RESEARCH_CONTROL and "name='also_web'" in atlas_home_web.RESEARCH_CONTROL
    call, sent, _, _ = _setup(world, site)
    status, home, _ = call("/home")
    assert status == 200 and "name='also_web'" not in home  # the Core's Internet switch is off by default
    assert sent == []


def test_an_ask_without_the_tick_sends_nothing_public(world, site):
    call, sent, _, _ = _setup(world, site)
    call("/chat", {"q": QUESTION})
    assert sent == []
    assert atlas_chat_web.RESEARCH_PAGE_LINES == 12
