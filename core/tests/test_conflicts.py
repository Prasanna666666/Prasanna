"""UC-010: when the passages an answer cites state different figures for the same thing, the answer says so and shows every figure with its source
and date; Atlas prefers none of them. Detection is deterministic code over the cited text, never the model. Synthetic data only."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from conftest import FixtureStore, StubModel, World, evidence, grant, request

from atlas_core.answer import find_conflicts
from atlas_core.contracts import ContractError, validate
from atlas_core.evidence import StoredSource, dated
from atlas_core.gate import ModelAnswer, ModelContext

QUOTE_A = StoredSource("quotea01", "documents", "Quote A: the total price is 900.00 euro.", dated="2026-01-05T09:00:00+00:00")
QUOTE_B = StoredSource("quoteb01", "documents", "Quote B, revised: the total price is 950.00 euro.", dated="2026-02-10T09:00:00+00:00")
SAME_B = StoredSource("quoteb02", "documents", "Quote B, revised: the total price is 900.00 euro.")
OTHER = StoredSource("deliv001", "documents", "Delivery: the shipping fee is 950.00 euro.")


def cite(*sources: StoredSource) -> list[dict]:
    return [{"evidence": evidence(s, 0, len(s.text))} for s in sources]


def test_two_cited_sources_that_state_different_figures_for_the_same_thing_are_reported_with_source_and_date():
    store = FixtureStore([QUOTE_A, QUOTE_B])
    found = find_conflicts(cite(QUOTE_A, QUOTE_B), store)
    assert found == [
        {
            "figures": [
                {"citation": 0, "value": 900.0, "source_id": "quotea01", "source_type": "documents", "dated": "2026-01-05T09:00:00+00:00"},
                {"citation": 1, "value": 950.0, "source_id": "quoteb01", "source_type": "documents", "dated": "2026-02-10T09:00:00+00:00"},
            ]
        }
    ]
    assert find_conflicts(cite(QUOTE_B, QUOTE_A), store)[0]["figures"][0]["source_id"] == "quotea01"  # ordered by value, never by which is "preferred"


@pytest.mark.parametrize(
    "sources",
    [
        (QUOTE_A, SAME_B),  # the same figure in both: no disagreement
        (QUOTE_A, OTHER),  # different things (a total price and a shipping fee)
        (QUOTE_A, QUOTE_A),  # one source cited twice
        (QUOTE_A,),
    ],
)
def test_agreeing_figures_different_things_or_a_single_source_are_not_a_conflict(sources):
    assert find_conflicts(cite(*sources), FixtureStore([QUOTE_A, SAME_B, OTHER])) == []


def test_a_citation_that_does_not_resolve_is_ignored_by_the_conflict_check():
    stale = {"evidence": {**evidence(QUOTE_B, 0, len(QUOTE_B.text)), "version_sha256": "0" * 64}}
    assert find_conflicts([*cite(QUOTE_A), stale], FixtureStore([QUOTE_A, QUOTE_B])) == []


def test_a_stored_time_becomes_an_iso_utc_time_and_an_unusable_one_none():
    assert dated(1767603600.25) == "2026-01-05T09:00:00+00:00"
    assert dated(None) is None and dated(float("inf")) is None


@dataclass
class CiteAll(StubModel):
    """Says both figures and cites every passage it was given."""

    def generate(self, context: ModelContext) -> ModelAnswer:
        self.calls.append(context)
        text = "Quote A says 900.00 euro and the revised Quote B says 950.00 euro."
        return ModelAnswer(text, tuple({"evidence": p["evidence"]} for p in context.passages), self.language)


def test_the_api_1_1_answer_shows_the_conflict_and_says_the_sources_disagree(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    task = w.run_new(request())["task_id"]
    v11 = w.service.answer_v11(task)
    validate("AnswerEnvelope", v11, "1.1")
    assert "sources_disagree" in v11["limitations"]
    assert [f["value"] for f in v11["conflicts"][0]["figures"]] == [900.0, 950.0]
    assert {f["dated"] for f in v11["conflicts"][0]["figures"]} == {QUOTE_A.dated, QUOTE_B.dated}
    v10 = w.service.answer(task)
    assert "conflicts" not in v10 and "sources_disagree" not in v10["limitations"]  # the frozen 1.0 envelope is unchanged
    validate("AnswerEnvelope", v10)


def test_agreeing_sources_give_no_conflict_and_no_limitation(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, SAME_B)}
    v11 = w.service.answer_v11(w.run_new(request())["task_id"])
    assert "conflicts" not in v11 and "sources_disagree" not in v11["limitations"]


def test_the_contract_ties_conflicts_and_the_sources_disagree_limitation_together(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    v11 = w.service.answer_v11(w.run_new(request())["task_id"])
    without_limitation = {**v11, "limitations": [x for x in v11["limitations"] if x != "sources_disagree"]}
    without_conflicts = {k: v for k, v in v11.items() if k != "conflicts"}
    one_figure = {**v11, "conflicts": [{"figures": v11["conflicts"][0]["figures"][:1]}]}
    free_text = {**v11, "conflicts": [{"figures": [{**f, "label": "total price"} for f in v11["conflicts"][0]["figures"]]}]}
    for bad in (without_limitation, without_conflicts, one_figure, free_text):
        with pytest.raises(ContractError):
            validate("AnswerEnvelope", bad, "1.1")
