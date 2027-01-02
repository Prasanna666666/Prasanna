"""PRD-4-06 / UC-L09 kind routing (`atlas_core.model_route`): the model names a question's kind (quick, research or long), and each kind maps to an
eligible local model when one exists. No keyword list, regex or word count decides the kind. An explicit owner choice is never substituted.
Synthetic questions, scripted model replies and model rows only; no model is loaded and nothing leaves the machine."""

from __future__ import annotations

import pytest

from atlas_core import model_route
from atlas_core.model_route import KINDS, LONG, QUICK, RESEARCH, choose, choose_for_kind, classify, kind_prompt, parse_kind

PRIMARY = {"model_id": "synthetic-primary", "role": "primary", "runtime": "stub"}
TEXT_FALLBACK = {"model_id": "synthetic-small", "role": "text_fallback", "runtime": "stub"}
MULTIMODAL = {"model_id": "synthetic-vision", "role": "multimodal_fallback", "runtime": "stub"}
DEEP = {"model_id": "synthetic-deep", "role": "deep", "runtime": "stub"}


def _model_says(word: str):
    """A scripted model that answers the classification prompt with `word` and records the prompts it was given."""
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return word

    ask.prompts = prompts  # type: ignore[attr-defined]
    return ask


@pytest.mark.parametrize("question", ["What time is it in a city?", "Draft a letter to the synthetic landlord", "Find sources for the study"])
def test_no_model_means_no_kind_whatever_the_words_of_the_question(question):
    # the old keyword rules are gone: drafting, research and length words decide nothing without the model
    assert classify(question) is None
    assert classify(question, None) is None


@pytest.mark.parametrize("question", ["", "   "])
def test_an_empty_question_is_never_sent_to_the_model(question):
    ask = _model_says("quick")
    assert classify(question, ask) is None
    assert ask.prompts == []


@pytest.mark.parametrize(("reply", "kind"), [("quick", QUICK), ("research", RESEARCH), ("long", LONG), (" Long. ", LONG), ("RESEARCH", RESEARCH)])
def test_the_model_reply_is_the_kind_when_it_is_exactly_one_option(reply, kind):
    assert classify("any synthetic question", _model_says(reply)) == kind


@pytest.mark.parametrize("reply", ["", "maybe", "quick and research", "I think it is long because it asks for a draft", "lon", "quick\nlong", None, 3])
def test_a_reply_that_is_not_one_option_word_gives_no_kind(reply):
    assert parse_kind(reply) is None
    assert classify("any synthetic question", lambda _prompt: reply) is None  # type: ignore[arg-type,return-value]


def test_the_prompt_gives_the_model_the_three_options_and_the_question():
    prompt = kind_prompt("Compare the two synthetic plans")
    for word in KINDS:
        assert word in prompt
    assert prompt.endswith("Compare the two synthetic plans")
    ask = _model_says("research")
    classify("Compare the two synthetic plans", ask)
    assert ask.prompts == [prompt]


def test_model_chosen_kind_maps_to_the_everyday_model_for_that_kind():
    eligible = [PRIMARY, TEXT_FALLBACK]
    assert choose("hello there", eligible, ask=_model_says("quick")).model_id == "synthetic-small"
    assert choose("hello there", eligible, ask=_model_says("quick")).reason == "kind_mapping"
    assert choose("Find sources for the study", eligible, ask=_model_says("research")).model_id == "synthetic-primary"
    assert choose("Draft a letter", eligible, ask=_model_says("long")).model_id == "synthetic-primary"


def test_without_a_kind_auto_is_the_default_chain_and_is_said_so():
    result = choose("Draft a letter", [PRIMARY, TEXT_FALLBACK])  # no ask: nothing decided here
    assert (result.kind, result.model_id, result.reason) == (None, None, "no_kind")
    assert choose("Draft a letter", [PRIMARY], ask=_model_says("garbage")).reason == "no_kind"


def test_quick_falls_back_to_primary_when_no_text_fallback_is_installed():
    result = choose("hello there", [PRIMARY], ask=_model_says("quick"))
    assert (result.kind, result.model_id, result.reason) == (QUICK, "synthetic-primary", "kind_mapping")


def test_research_uses_text_fallback_when_no_primary_is_eligible():
    result = choose("Find sources for the study", [TEXT_FALLBACK], ask=_model_says("research"))
    assert (result.kind, result.model_id, result.reason) == (RESEARCH, "synthetic-small", "kind_mapping")


def test_no_mapping_returns_none_so_the_default_auto_chain_decides():
    result = choose("hello there", [MULTIMODAL, DEEP], ask=_model_says("quick"))
    assert (result.kind, result.model_id, result.reason) == (QUICK, None, "no_mapping")


def test_no_eligible_model_at_all_is_no_mapping():
    assert choose_for_kind(LONG, []).reason == "no_mapping"


def test_deep_tier_is_never_mapped_even_when_it_is_the_only_model():
    assert choose("Draft a letter", [DEEP], ask=_model_says("long")).model_id is None


def test_multimodal_fallback_is_never_used_for_text():
    assert choose("hello there", [MULTIMODAL, PRIMARY], ask=_model_says("quick")).model_id == "synthetic-primary"


def test_mapping_picks_a_stable_model_when_a_role_has_several():
    eligible = [{"model_id": "b-primary", "role": "primary"}, {"model_id": "a-primary", "role": "primary"}]
    assert choose_for_kind(LONG, eligible).model_id == "a-primary"


def test_an_unknown_kind_passed_in_is_refused():
    with pytest.raises(ValueError, match="unknown_kind"):
        choose_for_kind("drafting", [PRIMARY])


def test_explicit_owner_choice_is_used_alone_and_never_mapped():
    result = choose("hello there", [PRIMARY, TEXT_FALLBACK], choice="synthetic-primary", ask=_model_says("quick"))
    assert (result.kind, result.model_id, result.reason) == (QUICK, "synthetic-primary", "owner_choice")


def test_explicit_owner_choice_is_used_even_when_no_kind_was_given():
    assert choose("hello there", [PRIMARY], choice="synthetic-primary").reason == "owner_choice"


def test_explicit_owner_choice_that_is_not_eligible_is_refused_not_substituted():
    with pytest.raises(ValueError, match="model_not_eligible"):
        choose("hello there", [PRIMARY], choice="synthetic-missing", ask=_model_says("quick"))


def test_explicit_deep_choice_is_honoured_when_the_app_lists_it_as_eligible():
    # the app lists the deep tier only in Research mode; a listed deep choice is the owner's own explicit route
    assert choose("Draft a letter", [PRIMARY, DEEP], choice="synthetic-deep", ask=_model_says("long")).model_id == "synthetic-deep"


def test_result_carries_no_question_text():
    result = choose("Draft a letter about the synthetic secret phrase", [PRIMARY], ask=_model_says("long"))
    assert "secret" not in repr(result)
    assert result.model_id == "synthetic-primary"


def test_route_kind_version_moved_because_the_kind_is_now_the_models_choice():
    assert model_route.ROUTE_KIND_VERSION == "3"


def test_kind_prompt_uses_prior_user_questions_to_resolve_follow_ups():
    prompt = kind_prompt("And last year?", ("What did the boiler repair cost?",))
    assert "What did the boiler repair cost?" in prompt
    assert "Current question:\nAnd last year?" in prompt
    assert prompt.endswith("And last year?")


def test_kind_prompt_bounds_prior_question_context():
    prompt = kind_prompt("And last year?", ("x" * 2000,))
    assert len(prompt) < 800
    assert "x" * 320 in prompt
    assert "x" * 321 not in prompt
