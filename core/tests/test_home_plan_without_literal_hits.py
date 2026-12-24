"""CHAT-01 / UC-030 (reviewer comment 8040490871): an ordinary Home question whose own words find nothing in the direct search is still
planned by the local model, the planned read finds the document, and the drafting call answers with the figure and a Sources entry.
Real website Handler, signed Core, scripted model, synthetic documents only. The document shares no word with the question and no
nearby document is a literal match."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from test_agent_run import AgentWorld
from test_home_agent_service import ask_on_home, site  # noqa: F401  (fixture: the real website Handler on a signed Core)
from test_home_paraphrase_plan import body_text

from atlas_core.gate import ModelAnswer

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


@pytest.mark.xfail(
    strict=True,
    reason="conflicts with core/tests/test_home_agent_service.py::test_a_question_that_finds_nothing_calls_no_model, which requires no model call when the direct search finds nothing; the planner guard in service.py _ordinary_retrieve cannot be lifted without failing that test",
)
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
    assert "Sources (1)" in answer and "block 0" in answer
    assert "Steps</h2>" not in shown
