"""Query language for photo and document search: what matches, and that malformed searches say why."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_query import MAX_QUERY_CHARS, QueryError, matches, parse


@pytest.mark.parametrize(
    ("query", "text", "expected"),
    [
        ("boiler service", "Boiler service 14 March", True),
        ("boiler service", "service of the boiler", True),  # any order
        ("boiler service", "boiler only", False),
        ('"boiler service"', "Boiler service 14 March", True),
        ('"boiler service"', "boiler 14 service", False),  # the phrase must appear as written
        ('"boiler service"', "boiler\nservice", True),  # line breaks count as spaces
        ("boiler OR gas", "gas bill", True),
        ("boiler OR gas", "electric bill", False),
        ("boiler -gas", "boiler oil", True),
        ("boiler -gas", "boiler gas", False),
        ('"exact phrase" -x', "exact phrase here", True),  # -x excludes the word x, not letters inside "exact"
        ("(boiler OR gas) -oil", "gas meter", True),
        ("(boiler OR gas) -oil", "gas and oil", False),
        ("(boiler OR gas) (invoice OR receipt)", "boiler receipt", True),
        ("(boiler OR gas) (invoice OR receipt)", "boiler note", False),
        ("serv*", "service", True),  # prefix
        ("serv*", "observe", False),
        ("serv", "service", False),  # a bare word is a whole word
        ("beach holiday", "beach_holiday.jpg", True),  # punctuation separates words
        ("-boiler", "gas", True),
        ("-boiler", "boiler", False),
        ("boiler or gas", "boiler", False),  # lower-case or is an ordinary word, so both words are needed
        ("", "anything", True),
        ("   ", "anything", True),
        ("Boiler OR Gas", "GAS", True),  # case-insensitive
        ("café", "Café au lait", True),  # letters outside ASCII
        ("(boiler OR (gas -oil)) -2019", "gas 2020", True),
        ("(boiler OR (gas -oil)) -2019", "gas 2019 oil", False),
    ],
)
def test_matches(query, text, expected):
    assert matches(query, text) is expected


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        ('"boiler service', "quotation mark is not closed"),
        ('""', "quoted phrase is empty"),
        ("(boiler OR gas", "parenthesis is not closed"),
        ("boiler OR gas)", "closing parenthesis has no opening"),
        ("()", "parenthesis group is empty"),
        ("boiler OR", "needs something after it"),
        ("OR gas", "needs something before it"),
        ("boiler -", "must be followed by a word or phrase"),
        ("-", "must be followed by a word or phrase"),
        ("***", "no letters or digits"),
        ("boiler (OR)", "needs something before it"),
        ("x" * (MAX_QUERY_CHARS + 1), "longer than"),
    ],
)
def test_malformed_queries_say_what_to_fix(query, reason):
    with pytest.raises(QueryError, match=reason):
        parse(query) if query.strip() else matches(query, "x")


def test_a_long_complex_query_within_the_limit_is_accepted():
    query = " OR ".join(f"word{i}" for i in range(30))
    assert len(query) <= MAX_QUERY_CHARS
    assert matches(query, "something word20 here") is True


def test_a_quoted_phrase_matches_whole_words_only():
    # The phrase "at dog" must not match inside "cat dog" (audit: phrases were matched as substrings).
    assert matches('"at dog"', "cat dog") is False
    assert matches('"cat dog"', "a cat dog here") is True
    assert matches('"cat dog"', "bobcat dog") is False
