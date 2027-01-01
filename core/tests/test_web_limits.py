"""PRD-Q02 and PRD-Q09 on the website over a real Core with synthetic data: missing evidence is said plainly, and every bounded view says what it left out."""

from __future__ import annotations

import contextlib
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_goal_web
import atlas_home_web
import atlas_letter_web
import atlas_memory_web
from test_domain_answer import Model, clock
from test_memory import MemoryWorld
from test_reviewed_domain_ask import Fixture

from atlas_core import documents, service
from atlas_core.answer import NO_EVIDENCE_TEXT
from atlas_core.domain_answer import answer_domain_question
from atlas_core.errors import CoreError
from atlas_core.evidence import StoredSource
from atlas_core.explain import MAX_LISTED, summary
from atlas_core.gate import ModelAnswer
from atlas_core.official_letter import admin_proposal, read_letter


@pytest.fixture
def world(tmp_path):
    w = MemoryWorld(tmp_path)
    yield w
    w.close()


def start(world, files):
    for name, text in files.items():
        (world.docs / name).write_text(text, encoding="utf-8")
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    world.enable(core, "documents")
    world.wait_indexed(core)
    return core, link


def ask(core, link, question):
    task_id = atlas_chat_web.start(link, question)
    assert task_id
    with contextlib.suppress(CoreError):  # the started Core's own worker may already have taken this task
        core.service.run(task_id)
    for _ in range(600):
        if link.task(task_id, "")["state"] in atlas_chat_web.TERMINAL:
            return task_id, atlas_chat_web.block(link, task_id, page="/home")
        time.sleep(0.05)
    raise AssertionError("the task did not finish")


def test_an_ordinary_question_with_no_local_evidence_says_so_and_writes_no_answer(world):
    core, link = start(world, {"boiler.txt": "The synthetic boiler was serviced in March."})
    calls = []

    def planner(model_id, context, max_context, should_stop=lambda: False):
        calls.append((context.purpose, context.sources, context.passages))
        return ModelAnswer(text='{"lookups": [{"source": "documents", "query": "zebra lighthouse"}]}')

    world.runtime.complete = planner
    _, page = ask(core, link, "zebra quokka lighthouse?")
    # one lookup plan, then one reply that is given no passage; under load the Core's own worker may run the task alongside this test's call
    assert list(dict.fromkeys(calls)) == [("plan", ("documents",), ()), ("reply", (), ())]
    assert NO_EVIDENCE_TEXT in page
    assert "class='citations'" not in page and "best matching passages only" not in page


def test_a_search_with_no_match_says_no_answer_is_available_or_verified():
    class Link:
        def task(self, task_id, what):
            return None if what == "answer" else {"state": "partial_no_results", "results": [], "coverage": []}

    page = atlas_chat_web._finished(Link(), "task-0000001", {"objective": "zebra", "state": "completed"})
    assert "I found nothing about that in your sources." in page


def test_an_ask_and_a_search_that_reach_the_passage_limit_say_so(world):
    assert atlas_chat_web.PASSAGE_CAP == documents.RESULT_LIMIT
    cap = documents.RESULT_LIMIT
    core, link = start(world, {f"boiler{n:03d}.txt": f"Synthetic boiler note {n}." for n in range(cap + 4)})
    world.runtime.current = "boiler"
    world.runtime.scripts["boiler"] = {"mode": "honest", "answer": "Synthetic boiler note.", "quote": "Synthetic boiler note", "lang": "en"}
    _, page = ask(core, link, "synthetic boiler")
    assert f"at most {cap} from each source in one search; other matches may exist" in page
    searched = atlas_chat_web.filtered_search(link, "boiler", {})
    assert f"searched, at least {cap} matched" in searched and f"Only the best {cap} are returned" in searched


def test_saved_facts_beyond_those_shown_are_counted_and_overlong_entries_are_refused_not_cut(world):
    core, link = start(world, {"garage.txt": "The synthetic garage door is blue."})
    for n in range(7):
        assert link.post(atlas_memory_web.REMEMBER, {"text": f"synthetic garage fact {n}", "topic": "garage"})
    world.runtime.current = "garage"
    world.runtime.scripts["garage"] = {"mode": "honest", "answer": "The door is blue.", "quote": "blue", "lang": "en"}
    _, page = ask(core, link, "garage")
    assert "2 more saved facts match and are not shown beside this answer" in page

    def send(path, form):
        return atlas_memory_web.handle(path, form, link.post, link.fetch).decode()

    long = "x" * 2001
    assert "Nothing was saved: the fact is 2001 characters and the limit is 2000" in send("/memory/remember", {"text": long})
    assert "the topic is 121 characters" in send("/memory/remember", {"text": "synthetic", "topic": "t" * 121})
    assert "Nothing was searched" in send("/memory/search", {"query": "q" * 201})
    item = link.post(atlas_memory_web.SEARCH, {"query": "fact 0"})["items"][0]
    form = {"memory_id": item["memory_id"], "version": "1", "text": long}
    assert "Nothing changed: the fact is 2001 characters" in send("/memory/correct", form)
    assert link.post(atlas_memory_web.SEARCH, {"query": "fact 0"})["items"][0]["version"] == 1


def test_a_shortened_past_question_is_marked_and_the_ones_not_listed_are_counted(world, monkeypatch):
    core, link = start(world, {"a.txt": "synthetic"})
    long = "zebra " * 60 + "lighthouse-end"
    for question in ("first zebra", "second zebra", long):
        ask(core, link, question)
    page = atlas_home_web.history_page(link).decode()
    assert long[:199] + "…" in page and "lighthouse-end" not in page and "not listed" not in page  # the cut is marked
    monkeypatch.setattr(service, "CONVERSATION_LIMIT", 1)
    page = atlas_home_web.history_page(link).decode()
    assert "2 more are not listed: the list shows 1 at a time" in page and "Search for a word" in page
    refused = atlas_home_web.history_page(link, "q" * 201).decode()
    assert "the limit is 200" in refused and "It was not used" in refused


def test_a_letter_never_loses_quoted_lines_or_owner_entries_without_saying_so():
    text = "\n".join(f"You must pay £{n}.00 for synthetic item number {n} before the end." for n in range(1, 40))
    reading = read_letter(text)
    evidence = atlas_letter_web._evidence(reading)
    assert len(evidence) <= atlas_letter_web.EVIDENCE_LIMIT and "more quoted lines did not fit" in evidence
    assert "34 more requests are not copied here" in admin_proposal(reading, "Synthetic")["fields"]["letter_notes"]
    page = atlas_letter_web.handle("/letters/read", {"issuer": "i" * 121, "letter": text}, None, date(2026, 12, 20)).decode()
    assert "longer than 120 characters" in page


def test_the_goal_page_refuses_an_overlong_goal_instead_of_cutting_it():
    class Link:
        def post(self, *args):
            raise AssertionError("nothing is sent")

    page = atlas_goal_web.handle("/goal/preview", {"goal": "g" * 300, "outcome": "o" * 200}, Link()).decode()
    assert "the limit is 400. Nothing was read" in page


def test_a_source_used_only_in_part_is_not_reported_as_a_bare_count():
    coverage = {"sources": [{"source_type": "documents", "state": "partial", "searched": 16, "total": None}]}
    page = atlas_chat_web._answer_coverage({"coverage": coverage})
    assert "documents: only part of it was used, because a search or listing limit was reached" in page


def test_conflicts_left_out_of_an_answer_are_said():
    figure = {"source_type": "documents", "exact_value": "1"}
    page = atlas_chat_web._conflicts({"conflicts": [{"figures": [figure], "more_figures": 3}], "more_groups": 4})
    assert "3 more differing figures are not listed" in page and "4 more disagreements are not listed" in page


def test_a_domain_answer_that_reads_only_some_lines_says_it_was_cut():
    lines = [f"2026-12-01 Synthetic item {n} 1.00 EUR" for n in range(20)]
    envelope = answer_domain_question("finance", lines, "What was spent?", {"finance": "finance-1"}.get, Model(), clock)
    assert "context_truncated" in envelope["limitations"]


def test_a_comparison_counts_the_records_the_model_was_never_given():
    f = Fixture()
    records = [StoredSource(f"record-{n:032d}", "finance", f.record.text, sensitivity="restricted") for n in range(5)]

    class Many(Fixture):
        def get(self, source_id):
            return next((r for r in records if r.source_id == source_id), None)

        def search(self, source_type, query):
            for record in records:
                self.record = record
                yield from Fixture.search(self, source_type, query)

    many = Many()
    report, _ = replace(many.ask).answer(many.request, lambda: True)
    assert report["status"] == "verified_quotes" and report["left_out"] >= 3


def test_a_source_explanation_says_when_its_figure_list_is_at_the_limit():
    figures = [f"{n} EUR" for n in range(MAX_LISTED)]
    reasons = {"supports": [{"checked": True, "figures": figures, "dates": []}], "unproven_figures": [], "unproven_dates": [], "verification": "verified"}
    said = summary("documents", {"kind": "page", "page": 1}, {"dated_kind": "unknown"}, reasons, 0)
    assert f"At most {MAX_LISTED} figures" in said
