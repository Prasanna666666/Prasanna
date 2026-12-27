"""PRD-4-06 / UC-L09 kind routing (`atlas_core.model_route`): a question is classed quick, research or long, and each class maps to an eligible local
model when one exists. An explicit owner choice is never substituted. Synthetic questions and model rows only; no model is loaded and nothing leaves the machine."""

from __future__ import annotations

import pytest

from atlas_core import model_route
from atlas_core.model_route import LONG, QUICK, RESEARCH, choose, classify

PRIMARY = {"model_id": "synthetic-primary", "role": "primary", "runtime": "stub"}
TEXT_FALLBACK = {"model_id": "synthetic-small", "role": "text_fallback", "runtime": "stub"}
MULTIMODAL = {"model_id": "synthetic-vision", "role": "multimodal_fallback", "runtime": "stub"}
DEEP = {"model_id": "synthetic-deep", "role": "deep", "runtime": "stub"}


@pytest.mark.parametrize(
    "question",
    [
        "What time is it in a city?",
        "hello there",
        "Is it raining today?",
        "What is the capital of a synthetic country?",
        "Thanks, that helps",
    ],
)
def test_short_factual_or_chat_questions_are_quick(question):
    assert classify(question) == QUICK


@pytest.mark.parametrize(
    "question",
    [
        "Find sources for the synthetic bridge study",
        "According to the notes, what did the example council decide?",
        "Compare the two synthetic plans",
        "Give me the latest news about example widgets",
        "Cite the evidence for the sample claim",
    ],
)
def test_questions_needing_sources_or_facts_are_research(question):
    assert classify(question) == RESEARCH


def test_several_questions_in_one_message_are_research():
    assert classify("How many? Which one? Where is it? Who asked?") == RESEARCH


@pytest.mark.parametrize(
    "question",
    [
        "Draft a letter to the synthetic landlord about the lease",
        "Please rewrite this paragraph about the sample trip",
        "Analyse the synthetic budget for next quarter",
        "Write an essay about example rivers",
    ],
)
def test_drafting_and_analysis_are_long(question):
    assert classify(question) == LONG


def test_a_very_long_question_without_keywords_is_long():
    question = " ".join(["example"] * (model_route.LONG_WORDS + 5))
    assert classify(question) == LONG


def test_drafting_wins_over_research_words():
    # a draft that cites sources is a drafting task first
    assert classify("Draft a report with sources about the synthetic river") == LONG


def test_classification_is_deterministic_and_ignores_case_and_spacing():
    assert classify("  DRAFT   a note  ") == classify("draft a note") == LONG
    assert classify("What is it?") == classify("What is it?") == QUICK


def test_empty_and_none_like_questions_are_quick():
    assert classify("") == QUICK
    assert classify("   ") == QUICK


def test_auto_maps_quick_to_text_fallback_and_research_and_long_to_primary():
    eligible = [PRIMARY, TEXT_FALLBACK]
    assert choose("hello there", eligible).model_id == "synthetic-small"
    assert choose("hello there", eligible).reason == "kind_mapping"
    assert choose("Find sources for the synthetic study", eligible).model_id == "synthetic-primary"
    assert choose("Draft a letter to the landlord", eligible).model_id == "synthetic-primary"


def test_quick_falls_back_to_primary_when_no_text_fallback_is_installed():
    result = choose("hello there", [PRIMARY])
    assert (result.kind, result.model_id, result.reason) == (QUICK, "synthetic-primary", "kind_mapping")


def test_research_uses_text_fallback_when_no_primary_is_eligible():
    result = choose("Find sources for the synthetic study", [TEXT_FALLBACK])
    assert (result.kind, result.model_id, result.reason) == (RESEARCH, "synthetic-small", "kind_mapping")


def test_no_mapping_returns_none_so_the_default_auto_chain_decides():
    result = choose("hello there", [MULTIMODAL, DEEP])
    assert (result.kind, result.model_id, result.reason) == (QUICK, None, "no_mapping")


def test_no_eligible_model_at_all_is_no_mapping():
    assert choose("Draft a letter", []).reason == "no_mapping"


def test_deep_tier_is_never_mapped_even_when_it_is_the_only_model():
    assert choose("Draft a letter", [DEEP]).model_id is None


def test_multimodal_fallback_is_never_used_for_text():
    assert choose("hello there", [MULTIMODAL, PRIMARY]).model_id == "synthetic-primary"


def test_mapping_picks_a_stable_model_when_a_role_has_several():
    eligible = [{"model_id": "b-primary", "role": "primary"}, {"model_id": "a-primary", "role": "primary"}]
    assert choose("Draft a letter", eligible).model_id == "a-primary"


def test_explicit_owner_choice_is_used_alone_and_never_mapped():
    result = choose("hello there", [PRIMARY, TEXT_FALLBACK], choice="synthetic-primary")
    assert (result.kind, result.model_id, result.reason) == (QUICK, "synthetic-primary", "owner_choice")


def test_explicit_owner_choice_that_is_not_eligible_is_refused_not_substituted():
    with pytest.raises(ValueError, match="model_not_eligible"):
        choose("hello there", [PRIMARY], choice="synthetic-missing")


def test_explicit_deep_choice_is_honoured_when_the_app_lists_it_as_eligible():
    # the app lists the deep tier only in Research mode; a listed deep choice is the owner's own explicit route
    assert choose("Draft a letter", [PRIMARY, DEEP], choice="synthetic-deep").model_id == "synthetic-deep"


def test_result_carries_no_question_text():
    result = choose("Draft a letter about the synthetic secret phrase", [PRIMARY])
    assert "secret" not in repr(result)
    assert result.model_id == "synthetic-primary"
