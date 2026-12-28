"""PRD-Q02 / UC-002: a right answer is not lost to a miscopied quote, a period no record states is not shown, and one that fails gets one second try."""

from types import SimpleNamespace

import pytest

from atlas_core.answer import _periods, with_missing_citations
from atlas_core.evidence import settle_quote
from atlas_core.mlx_runtime import RETRY_INSTRUCTIONS, build_prompt, parse_answer

POLICY = "Home insurance policy\nYour policy renews on 14 January 2027.\nThe yearly premium is EUR 342.00.\n"


@pytest.mark.parametrize(
    ("quote", "exact"),
    [
        ("The yearly premium is EUR 342.00.", "The yearly premium is EUR 342.00."),
        ("the  yearly premium is eur 342.00", "The yearly premium is EUR 342.00"),
        ("Your policy renews 14 January 2027", "Your policy renews on 14 January 2027."),
        ("The yearly premium is EUR 999.00", None),  # another figure is another fact
        ("Your boiler was serviced", None),
        ("...", None),
    ],
)
def test_a_miscopied_quote_is_settled_on_the_exact_words_or_not_at_all(quote, exact):
    assert settle_quote(quote, POLICY) == exact
    assert exact is None or exact in POLICY


def _context(*texts, **more):
    passages = tuple({"text": text, "evidence": {"source_type": "documents", "source_id": str(at)}} for at, text in enumerate(texts))
    return SimpleNamespace(question="q", passages=passages, purpose="answer", truncated=False, web_tool=False, web=(), facts=(), turns=(), sources=(), **more)


def test_a_quote_from_another_passage_is_cited_where_it_stands():
    raw = '{"answer": "It renews.", "citations": [{"passage": 1, "quote": "your policy renews on 14 January 2027"}]}'
    citation = parse_answer(raw, _context("Rent record", POLICY)).citations[0]
    assert citation["evidence"]["source_id"] == "1" and citation["quote"] == "Your policy renews on 14 January 2027"


def test_an_invented_quote_is_left_for_the_check_to_refuse():
    raw = '{"answer": "It costs EUR 5.", "citations": [{"passage": 1, "quote": "It costs EUR 5"}]}'
    assert parse_answer(raw, _context(POLICY)).citations[0]["quote"] == "It costs EUR 5"


def test_periods_are_read_the_same_way_however_they_are_written():
    assert _periods("EUR 342 per year") == _periods("the yearly premium") == _periods("annual cost") == {"year"}
    assert _periods("due each month") == {"month"} and _periods("paid in December") == set()


def test_a_stated_figure_without_a_citation_gets_the_exact_line_it_stands_in():
    first = {"text": POLICY, "evidence": {"source_id": "policy"}}
    other = {"text": "Water damage is covered up to EUR 25,000.", "evidence": {"source_id": "cover"}}
    given = [{"evidence": first["evidence"], "quote": "The yearly premium is EUR 342.00."}]
    draft = "The yearly premium is EUR 342.00. Water damage is covered up to EUR 25,000."
    full = with_missing_citations(draft, given, [first, other])
    assert [c["quote"] for c in full] == ["The yearly premium is EUR 342.00.", "Water damage is covered up to EUR 25,000."]
    assert with_missing_citations("The boiler costs EUR 9.", given, [first, other]) == tuple(given)  # no passage holds it: nothing is added


def test_only_a_second_try_is_told_that_the_first_did_not_match():
    assert RETRY_INSTRUCTIONS not in build_prompt(_context(POLICY)) and RETRY_INSTRUCTIONS in build_prompt(_context(POLICY, again=True))
