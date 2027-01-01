"""CHAT-01 / UC-030 (reviewer comment 8040490871): an ordinary Home question whose own words find nothing in the direct search is still
planned by the local model, the planned read finds the document, and the drafting call answers with the figure and a Sources entry.
Real website Handler, signed Core, scripted model, synthetic documents only. The document shares no word with the question and no
nearby document is a literal match."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from test_agent_run import AgentWorld
from test_home_agent_service import ask_on_home, remove_models, site  # noqa: F401  (fixture: the real website Handler on a signed Core)
from test_home_paraphrase_plan import body_text

from atlas_core.answer import NO_EVIDENCE_TEXT
from atlas_core.gate import ModelAnswer
from atlas_core.records import Record

FIGURE_DOC = "insurance.txt"
FIGURE_TEXT = "The annual buildings insurance premium is 1,286.50 EUR, payable on 2027-03-01."
NEARBY_DOC = "shed.txt"
NEARBY_TEXT = "The garden hose is stored in the shed."
# no word of the question appears in either document, so the direct search finds nothing and no literal match is nearby
QUESTION = "What yearly sum keeps my home covered?"
PLAN_QUERY = "buildings insurance premium"
FIGURE = "1,286.50"


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    for fixture in w.docs.iterdir():
        fixture.unlink()
    (w.docs / FIGURE_DOC).write_text(FIGURE_TEXT)
    (w.docs / NEARBY_DOC).write_text(NEARBY_TEXT)
    yield w
    w.close()


def scripted(core, plan, seen):
    """Records every call with its purpose and passages. The planning reply is the plan; the drafting call cites the passage that holds
    the figure and nothing else."""

    def generate(token, context, now):
        seen.append({"purpose": context.purpose, "question": context.question, "passages": list(context.passages)})
        if context.purpose == "plan":
            return ModelAnswer(text=json.dumps(plan))
        cited = [p for p in context.passages if FIGURE in p["text"]]
        text = f"It is {FIGURE} EUR." if cited else "Not found."
        return ModelAnswer(text=text, citations=tuple({"evidence": p["evidence"], "quote": FIGURE} for p in cited[:1]))

    core.service._model.generate = generate


def test_a_question_with_no_literal_hit_is_still_planned_and_the_planned_read_answers_with_the_figure_and_a_source(world, site):  # noqa: F811
    core = world.open()
    seen: list = []
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, seen)
    _, record, shown = ask_on_home(world, core, *site, QUESTION)

    assert record["state"] == "completed"
    plan_calls = [call for call in seen if call["purpose"] == "plan"]
    answer_calls = [call for call in seen if call["purpose"] == "answer"]
    assert len(plan_calls) == 1, "the planning call must run even though the direct search found nothing"
    assert plan_calls[0]["question"] == QUESTION and plan_calls[0]["passages"] == []  # planned from the owner's words alone, no passage
    assert len(answer_calls) == 1
    retrieved = [p for p in answer_calls[0]["passages"] if FIGURE in p["text"]]
    assert retrieved and retrieved[0]["evidence"]["source_type"] == "documents"  # the planned read reached the drafting call

    answer = body_text(shown)
    assert f"It is {FIGURE} EUR." in answer
    assert "aria-label='Sources'" in shown and FIGURE_DOC.rsplit(".", 1)[0] in answer and "block 0" in answer
    assert "Steps</h2>" not in shown


def test_a_planned_lookup_that_finds_nothing_gives_an_explicit_no_source_answer_and_no_figure(world, site):  # noqa: F811
    core = world.open()
    seen: list = []
    scripted(core, {"lookups": [{"source": "documents", "query": "zebra lighthouse"}]}, seen)
    task_id, record, shown = ask_on_home(world, core, *site, QUESTION)
    assert record["state"] == "partially_completed" and [call["purpose"] for call in seen] == ["plan", "reply"]
    assert seen[-1]["passages"] == []
    answer = body_text(shown)
    assert "Not found." in answer and FIGURE not in answer and "Sources (" not in answer
    assert core.service._d.store.checkpoint(task_id)[1]["coverage_types"] == ["documents"]  # the searched source is still named
    assert "Mail (not part of this question)" in answer


def test_with_no_eligible_model_the_same_question_calls_no_model(world, site):  # noqa: F811
    core = world.open()
    seen: list = []
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, seen)
    remove_models(world)
    task_id, _, shown = ask_on_home(world, core, *site, QUESTION)
    assert seen == [] and NO_EVIDENCE_TEXT in body_text(shown)
    assert "chat_plan" not in core.service._d.store.checkpoint(task_id)[1]


def test_with_no_permitted_source_the_model_is_not_called(world):
    core = world.open()
    seen: list = []
    scripted(core, {"lookups": [{"source": "documents", "query": PLAN_QUERY}]}, seen)
    client = world.client()
    client.withdraw(client.consent()["grants"][0]["grant_id"])
    record = core.service.run(client.ask(QUESTION, ["documents"]))
    assert record["terminal_reason"] == "denied" and seen == []


def test_only_a_deep_model_plans_in_research_mode_only(world):
    core = world.open()
    primary = core.config.manifest.entries()[0]
    deep = replace(primary, role="deep")
    core.config = replace(core.config, manifest=SimpleNamespace(entries=lambda: (deep,)))
    assert (
        core._model_eligible("default") is False and core._model_eligible("research") is False
    )  # the deep tier alone is not an automatic choice (DECISIONS 8.3)
    assert core._mode_ready("research") is False
    core.config = replace(core.config, manifest=SimpleNamespace(entries=lambda: (primary,)))
    assert core._model_eligible("research") is True and core._mode_ready("research") is True  # research starts on the verified primary


def test_explicit_multi_source_plan_runs_source_scoped_specialists_before_synthesis(world, site):  # noqa: F811
    world.extra["search_own_records"] = True
    core = world.open()
    world.enable(core, "notes")
    invoice = "The boiler repair invoice total is 420 EUR."
    note = "My note says the engineer quoted 390 EUR before parts."
    (world.docs / "boiler-invoice.txt").write_text(invoice)
    core.indexes["documents"].scan()
    core.indexes["documents"].run(10)
    core.edits.create(Record("note-boiler", "notes", "2026-12-28", "Boiler repair", {"text": note}), origin="owner")
    core.indexes["notes"].scan()
    core.indexes["notes"].run(10)
    seen = []

    def generate(token, context, now):
        sources = tuple(sorted({p["evidence"]["source_type"] for p in context.passages}))
        seen.append((context.purpose, sources, tuple(role for role, _ in context.notes)))
        if context.purpose == "plan":
            return ModelAnswer(
                text=json.dumps(
                    {
                        "lookups": [
                            {"source": "documents", "query": "boiler repair invoice"},
                            {"source": "notes", "query": "boiler repair quote"},
                        ],
                        "team": True,
                    }
                )
            )
        if context.purpose == "specialist":
            assert len(sources) == 1, "each specialist must receive only its own source"
            return ModelAnswer(text=f"Reviewed {sources[0]} evidence.")
        citations = tuple({"evidence": passage["evidence"]} for passage in context.passages if passage["text"])
        return ModelAnswer(
            text="The boiler repair invoice total is 420 EUR. My note says the engineer quoted 390 EUR before parts.",
            citations=citations,
        )

    core.service._model.generate = generate
    build = core.service._builder.build

    def too_long_for_one(*args, **kwargs):  # helpers run only when the writer cannot hold every passage
        context = build(*args, **kwargs)
        return replace(context, truncated=True) if context.purpose == "answer" else context

    core.service._builder.build = too_long_for_one
    task_id, record, shown = ask_on_home(world, core, *site, "Compare my boiler invoice with my repair note.")
    checkpoint = core.service._d.store.checkpoint(task_id)[1]
    assert checkpoint["chat_plan"]["team"] is True
    assert checkpoint["chat_team"] is True and "specialist_grants" in checkpoint
    specialist_calls = [row for row in seen if row[0] == "specialist"]
    assert {row[1] for row in specialist_calls} == {("documents",), ("notes",)}
    answer_calls = [row for row in seen if row[0] == "answer"]
    assert answer_calls and set(answer_calls[-1][1]) == {"documents", "notes"}
    assert len(answer_calls[-1][2]) == 2
    assert "420 EUR" in body_text(shown) and "390 EUR" in body_text(shown)
    assert record["state"] == "completed"
