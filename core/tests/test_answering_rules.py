"""The answering rules' guidance items, each checked by the envelope builder (answer.py), not by the model: cite every claim, say when
nothing was found, never trust a total the model writes, and say what was not checked. Synthetic data only."""

import sys

sys.path.insert(0, "tests")
from conftest import DOC_PAGE1
from test_evidence_answer import DOC, PAGE1, STORE, _item, evidence

from atlas_core.answer import AnswerInput, build_envelope
from atlas_core.contracts import validate


def _cited(draft: str, **extra):
    citation = {"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}
    return build_envelope(AnswerInput("task0001", draft, [citation], ["documents"], extra.get("denied", []), [citation["evidence"]]), STORE)


def test_cite_every_claim_an_uncited_answer_is_never_verified():
    envelope = build_envelope(_item("The total due is 1250.50 euro.", []), STORE)
    validate("AnswerEnvelope", envelope)
    assert envelope["citations"] == [] and envelope["verification"]["status"] == "unverified"


def test_a_figure_with_no_citation_is_named_as_unproven():
    envelope = build_envelope(_item("The total due is 1250.50 euro.", []), STORE)
    assert envelope["verification"]["unproven_figures"] == [1250.5] and "figures_unproven" in envelope["limitations"]


def test_not_found_is_an_answer_and_is_shown_as_written():
    draft = "I did not find a payment to the plumber in your documents."
    envelope = build_envelope(_item(draft, []), STORE)
    assert envelope["answer"] == draft and envelope["citations"] == []
    assert envelope["verification"]["status"] == "unverified"


def test_no_totals_from_the_model_a_figure_the_passages_do_not_hold_is_flagged():
    envelope = _cited("The total due is 9999.99 euro.")
    assert 9999.99 in envelope["verification"]["unproven_figures"]
    assert envelope["verification"]["status"] == "partially_verified" and "figures_unproven" in envelope["limitations"]


def test_no_totals_from_the_model_a_figure_the_passages_hold_is_not_flagged():
    envelope = _cited("The total due is 1250.50 euro.")
    assert 1250.50 not in envelope["verification"]["unproven_figures"]


def test_say_what_was_not_checked_a_denied_source_is_named_in_the_answer():
    denied = [{"source_type": "mail", "reason_code": "grant_revoked"}]
    envelope = _cited("The total due is 1250.50 euro.", denied=denied)
    assert "source_type_not_searched" in envelope["limitations"]
    assert {"source_type": "mail", "reason_code": "grant_revoked"} in envelope["not_searched"]
