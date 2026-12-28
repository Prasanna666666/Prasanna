"""CHAT-01: which words of a question are searched for. Synthetic data."""

import pytest

from atlas_core.documents import question_terms


@pytest.mark.parametrize(
    ("question", "searched"),
    [
        ("Which trips do I have coming up?", ["trip", "trips"]),
        ("How much did I spend this month?", ["month", "months", "spend", "spends"]),
        ("bill", ["bill", "bills"]),
        ("warranties", ["warranties", "warranty"]),
        ("What is this?", ["is", "this", "what"]),  # nothing but filler: searched as it is
        ("invoice 2026", ["2026", "invoice", "invoices"]),
        ("glass", ["glass", "glasss"]),
    ],
)
def test_the_subject_is_searched_and_not_the_filler(question, searched):
    assert question_terms(question) == searched


def test_a_word_of_another_script_is_left_as_it_is():
    assert question_terms("\u732b") == ["\u732b"]
