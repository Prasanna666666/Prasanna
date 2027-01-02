"""The model answers in its own words. For Finance and Health the Core withholds a draft only when a figure, a date or a fact is not in the cited text."""

from __future__ import annotations

import pytest
from conftest import FixtureStore, evidence

from atlas_core.answer import _RESTRICTED_WITHHELD, AnswerInput, build_envelope, plain_reply, recheck_saved_answer, says_not_found
from atlas_core.evidence import StoredSource

TEXT = "Your policy renews on 14 January 2027.\nThe yearly premium is EUR 342.00.\nThe rent is EUR 1,150.00.\nThe claim was not approved.\nWater damage is covered."


def _answer(draft: str, quotes: list[str]) -> tuple[dict, FixtureStore]:
    source = StoredSource("src-policy1", "documents", TEXT)
    store = FixtureStore([source])
    citations = []
    for quote in quotes:
        start = TEXT.index(quote)
        citations.append({"evidence": evidence(source, start, start + len(quote)), "quote": quote})
    item = AnswerInput("task-ownwords1", draft, citations, ["documents", "finance"], [], [c["evidence"] for c in citations])
    return build_envelope(item, store), store


RENEWS, PREMIUM, RENT, CLAIM = (
    "Your policy renews on 14 January 2027.",
    "The yearly premium is EUR 342.00.",
    "The rent is EUR 1,150.00.",
    "The claim was not approved.",
)


@pytest.mark.parametrize(
    ("draft", "quotes"),
    [
        ("Good news, your home insurance policy renews on 14 January 2027.", [RENEWS]),
        ("You pay a yearly premium of EUR 342.00 for it. Worth comparing a few offers before then.", [PREMIUM]),
        ("Your claim was not approved, sadly.", [CLAIM]),
        ("Your home insurance policy renews on January 14, 2027, and the yearly premium is EUR 342.00.", [RENEWS, PREMIUM]),  # the comma in a date ends nothing
    ],
)
def test_a_draft_in_the_models_own_words_is_shown_and_stays_shown_when_reopened(draft, quotes):
    envelope, store = _answer(draft, quotes)
    assert envelope["answer"] == draft
    assert envelope["verification"]["status"] == "partially_verified"  # the wording is not claimed as matched word for word
    assert recheck_saved_answer(envelope, store, restricted=True)["answer"] == draft


@pytest.mark.parametrize(
    ("draft", "quotes"),
    [
        ("Your policy costs EUR 999.00 a year.", [PREMIUM]),  # an invented amount
        ("Your policy renews on 15 January 2027.", [RENEWS]),  # an invented date
        ("The rent is EUR 342.00.", [PREMIUM, RENT]),  # a real amount given to the wrong thing
        ("Your claim was approved.", [CLAIM]),  # the cited text says the opposite
        ("Your rent is EUR 1,150.00 a year.", [RENT]),  # one payment is not a year of them
        ("Your boiler was serviced and costs EUR 342.00.", [PREMIUM]),  # the price of something else
    ],
)
def test_a_draft_with_an_unproven_figure_date_or_fact_is_still_withheld(draft, quotes):
    envelope, _ = _answer(draft, quotes)
    assert envelope["answer"] == _RESTRICTED_WITHHELD


@pytest.mark.parametrize(
    ("draft", "known", "shown"),
    [
        ("Hello! What can I help you with today?", ["hi"], True),
        ("I couldn't find a boiler invoice. Is it in a folder I can't see yet?", ["boiler invoice?"], True),
        ("It is 18 degrees in Rome.", ["weather in Rome", "web_lookup: status=searched; text=site: Rome 18 degrees"], True),
        ("It is 25 degrees in Rome.", ["weather in Rome", "web_lookup: status=searched; text=site: Rome 18 degrees"], False),  # a figure nothing said
        ("Your boiler was serviced in March.", ["boiler?"], False),  # a fact about the owner with no record behind it
        ('{"lookups": []}', ["boiler?"], False),
    ],
)
def test_a_reply_without_records_is_the_models_own_but_cannot_state_a_record(draft, known, shown):
    assert plain_reply(draft, known) is shown


def test_only_a_plain_not_found_counts_as_one():
    assert says_not_found("I couldn't find a boiler invoice. Want me to look somewhere else?", "boiler invoice?")
    assert not says_not_found("I couldn't find it. The claim was approved.", "claim?")
