"""CHAT-01 / UC-030: a Home question worded differently from the document it needs is planned by the local model as a read lookup, the
gate reads that source, and the drafting call answers from the retrieved passage. Real website Handler, signed Core, scripted model,
synthetic documents only. The planning call and the drafting call are separate model records."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
from test_agent_run import AgentWorld
from test_home_agent_service import ask_on_home, site  # noqa: F401  (fixture: the real website Handler on a signed Core)

from atlas_core.gate import ModelAnswer

# the document holds the figure in its own words; the question shares only the nearby note's words, so the figure is reached by the plan
FIGURE_DOC = "insurance.txt"
FIGURE_TEXT = "The annual buildings insurance premium is 1,286.50 EUR, payable on 2027-03-01."
NEARBY_TEXT = "The house keys are kept in the blue drawer."
QUESTION = "How much do I pay each year to keep the house covered?"  # a paraphrase: none of the figure's own words are in it
PLAN_QUERY = "buildings insurance premium"
FIGURE = "1,286.50"


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    for fixture in w.docs.iterdir():
        fixture.unlink()
    (w.docs / FIGURE_DOC).write_text(FIGURE_TEXT)
    (w.docs / "keys.txt").write_text(NEARBY_TEXT)
    yield w
    w.close()


def scripted(core, plan, seen):
    """Records every call with its purpose and the passages it was given. The plan is the reply to the planning call; the drafting call
    cites the passage that holds the figure, and says nothing else."""

    def generate(token, context, now):
        seen.append({"purpose": context.purpose, "question": context.question, "passages": list(context.passages)})
        if context.purpose == "plan":
            return ModelAnswer(text=json.dumps(plan))
        cited = [p for p in context.passages if FIGURE in p["text"]]
        text = f"It is {FIGURE} EUR." if cited else "Not found."
        return ModelAnswer(text=text, citations=tuple({"evidence": p["evidence"], "quote": FIGURE} for p in cited[:1]))

    core.service._model.generate = generate


def body_text(shown):
    """The answer block of the page as plain text, without the navigation around it."""
    start = shown.find("<div class='answer'>")
    end = shown.find("<div class='composer'>")
    return re.sub(r"<[^>]+>", " ", shown[start:end] if start >= 0 and end > start else shown)


def test_a_paraphrased_question_is_planned_read_through_the_gate_and_answered_from_the_retrieved_passage(world, site):  # noqa: F811
    core = world.open()
    seen: list = []
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, seen)
    _, record, shown = ask_on_home(world, core, *site, QUESTION)

    assert record["state"] == "completed"
    plan_calls = [call for call in seen if call["purpose"] == "plan"]
    answer_calls = [call for call in seen if call["purpose"] == "answer"]
    assert len(plan_calls) == 1 and len(answer_calls) == 1  # two separate model records: one planning call, one drafting call
    assert plan_calls[0]["passages"] == []  # the planning call never sees a passage
    assert plan_calls[0]["question"] == QUESTION  # planned from the owner's words alone
    retrieved = [p for p in answer_calls[0]["passages"] if FIGURE in p["text"]]
    assert retrieved and retrieved[0]["evidence"]["source_type"] == "documents"  # the gate read the planned source into the drafting call

    answer = body_text(shown)
    assert f"It is {FIGURE} EUR." in answer
    assert shown.count("<details name='source'>") == 1 and "block 0" in answer  # the Sources entry is there, with the passage's location
    assert "Steps</h2>" not in shown  # an ordinary question shows no plan steps


def test_the_page_says_which_sources_were_searched_and_which_were_not(world, site):  # noqa: F811
    core = world.open()
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, [])
    _, _, shown = ask_on_home(world, core, *site, QUESTION)

    answer = body_text(shown)
    assert "documents: 2 passages retrieved, 1 cited, 2 of 2 items checked" in answer  # what was searched, with counts
    assert "documents: fully checked (2 of 2 checked)" in answer  # the only searched source is reported complete, as read
    assert "Mail (not part of this question)" in answer  # sources that were not permitted or not part of the answer are named as not searched
    assert "Photos (not part of this question)" in answer and "the public web" in answer


def test_a_plan_naming_a_source_the_owner_did_not_allow_is_refused_and_only_the_permitted_source_is_read(world, site):  # noqa: F811
    core = world.open()
    seen: list = []
    scripted(core, {"lookups": [{"source": "mail", "query": PLAN_QUERY}]}, seen)
    task_id, _, shown = ask_on_home(world, core, *site, QUESTION)

    plan = core.service._d.store.checkpoint(task_id)[1]["chat_plan"]
    assert plan["proposed"] is False and plan["reason"] == "source_not_permitted"
    assert [call["purpose"] for call in seen] == ["plan", "answer"]
    assert all(FIGURE not in p["text"] for p in seen[0]["passages"])
    assert "mail" not in {p["evidence"]["source_type"] for p in seen[-1]["passages"]}
    assert "Mail (not part of this question)" in body_text(shown)


def test_the_sources_entry_names_the_document_the_figure_came_from(world, site):  # noqa: F811
    core = world.open()
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, [])
    task_id, _, shown = ask_on_home(world, core, *site, QUESTION)
    assert FIGURE_DOC.removesuffix(".txt") in body_text(shown)  # named without its file ending
    assert "block 0" in body_text(shown)  # and the place in that document
    assert FIGURE_DOC not in json.dumps(
        world.client()._json("GET", f"/v1/tasks/{task_id}/answer")
    )  # the answer carries no name; the page asks the owner-only reveal


def test_no_name_is_shown_for_a_document_that_changed_after_the_answer(world, site):  # noqa: F811
    core = world.open()
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, [])
    task_id, _, _ = ask_on_home(world, core, *site, QUESTION)
    link = site[0].core_link
    answer = link.task(task_id, "answer")
    assert FIGURE_DOC in atlas_chat_web._citations(answer, task_id, link)
    (world.docs / FIGURE_DOC).write_text("Replaced text.")
    assert FIGURE_DOC not in atlas_chat_web._citations(answer, task_id, link)


def test_an_unclassified_planning_error_degrades_to_no_plan_and_the_direct_result_stands(world, site):  # noqa: F811
    core = world.open()
    seen: list = []

    def generate(token, context, now):
        seen.append({"purpose": context.purpose, "passages": list(context.passages)})
        if context.purpose == "plan":
            raise ValueError("planner adapter broke")  # not a RuntimeFailure or ModelUnavailable: unclassified
        cited = [p for p in context.passages if NEARBY_TEXT in p["text"]]
        text = "The house keys are kept in the blue drawer." if cited else "Not found."
        return ModelAnswer(text=text, citations=tuple({"evidence": p["evidence"], "quote": NEARBY_TEXT} for p in cited[:1]))

    core.service._model.generate = generate
    task_id, record, shown = ask_on_home(world, core, *site, "where are the house keys kept?")

    assert record["state"] == "completed"  # the planning error does not fail the task
    assert [call["purpose"] for call in seen] == ["plan", "answer"]  # the plan was attempted once, then the drafting call ran
    assert FIGURE not in body_text(shown)  # the answer carries no figure that no passage or plan produced
    assert any(NEARBY_TEXT in p["text"] for p in seen[-1]["passages"])  # the direct search result is what the answer is drawn from
    plan = core.service._d.store.checkpoint(task_id)[1]["chat_plan"]
    # no plan: each permitted source is read with the owner's question
    assert plan["queries"] and all(q == "where are the house keys kept?" for q in plan["queries"].values())
    assert "The house keys are kept in the blue drawer." in body_text(shown)
