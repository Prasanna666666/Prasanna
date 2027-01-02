"""PRD-Q02 / UC-002: a right answer is not lost to a miscopied quote, a period no record states is not shown, and one that fails gets one second try."""

from types import SimpleNamespace

import pytest
from conftest import World, grant, request

from atlas_core.answer import _periods, standing, with_missing_citations
from atlas_core.evidence import settle_quote
from atlas_core.mlx_runtime import RETRY_INSTRUCTIONS, AnswerTextStream, build_prompt, parse_answer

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


def test_a_sentence_without_proof_is_left_out_and_the_rest_is_kept():
    def stands(text):
        return "EUR 999" not in text

    said = "It renews on 14 January 2027. The premium is EUR 342.00. It rises to EUR 999 later. Ring them in December."
    assert standing(said, stands) == "It renews on 14 January 2027. The premium is EUR 342.00. Ring them in December."
    assert standing("Two bills are due:\n- Rent\n- Gym EUR 999", stands) == "Two bills are due:\n- Rent"
    assert standing("It costs EUR 999. Later EUR 999 again. Fine.", stands) is None  # too little left: it is written again
    assert standing("It costs EUR 999. Later EUR 999 again. Rent is EUR 5.", stands, last=True) == "Rent is EUR 5."  # what is certain is still told
    assert standing("It costs EUR 999. Later EUR 999 again. Fine.", stands, last=True) is None  # but chatter alone is no answer


def test_an_answer_keeps_its_lists_and_bold_words_and_never_its_markup():
    import atlas_chat_web

    drawn = atlas_chat_web.worded("Pack **light**:\n- a coat\n- <script>x</script>\n\nHave fun.")
    assert (
        drawn
        == "<div class='reply rich'><p>Pack <strong>light</strong>:</p><ul><li>a coat</li><li>&lt;script&gt;x&lt;/script&gt;</li></ul><p>Have fun.</p></div>"
    )
    assert atlas_chat_web.worded("Just <b>words</b>.") == "<p class='reply'>Just &lt;b&gt;words&lt;/b&gt;.</p>"


RECORD = "merchant: Home insurance\namount: 28.50\ncurrency: EUR\n"


def test_a_plain_reply_is_quoted_from_the_passages_it_used():
    raw = "Your policy renews on 14 January 2027, and December's part was EUR 28.50.\n\nWorth a look before then.\nUSED: 1, 2, 9; LANGUAGE: en"
    answer = parse_answer(raw, _context(POLICY, RECORD))
    assert answer.text == "Your policy renews on 14 January 2027, and December's part was EUR 28.50.\n\nWorth a look before then."
    assert [c["quote"] for c in answer.citations] == ["Your policy renews on 14 January 2027.", RECORD] and answer.language.detected == "en"


def test_a_data_block_after_the_words_is_no_part_of_the_answer():
    answer = parse_answer('It renews in January.\n```json\n{"answer": "It ren', _context(POLICY))
    assert answer.text == "It renews in January." and answer.citations == ()


@pytest.mark.parametrize("size", [1, 3, 7, 500])
def test_a_plain_reply_arrives_as_it_is_written_without_its_last_line(size):
    raw = "Used well, it lasts.\n\n- USB lead\n- Unused\n\nUSED: 1; LANGUAGE: en"
    stream = AnswerTextStream()
    said = "".join(stream.feed(raw[at : at + size]) for at in range(0, len(raw), size))
    assert said.strip() == "Used well, it lasts.\n\n- USB lead\n- Unused"


def test_a_search_request_is_never_shown_as_words():
    stream = AnswerTextStream()
    assert stream.feed('{"skill": "search-sources", "args": {"query": "rent"}}') == ""


def test_a_plan_in_a_code_block_is_handed_on_as_it_was_written():
    raw = '```json\n{"lookups": [{"source": "documents", "query": "rent"}]}\n```'
    context = _context(POLICY)
    context.purpose = "plan"
    assert parse_answer(raw, context).text == raw


def test_a_right_answer_without_marked_sources_is_shown_with_the_lines_that_prove_it(tmp_path):
    world = World(tmp_path, [grant("finance", sensitivity="restricted")])
    world.model.mode = "no_citation"
    world.model.answer_text = "The statement balance is 99999.99. Another 888.00 is overdue. A further 777.00 was paid."
    record = world.run_new(request(["finance"]))
    answer = world.service.answer(record["task_id"])
    assert answer["answer"] == "The statement balance is 99999.99."  # the part without proof is left out, the rest is not withheld
    assert "99999.99" in answer["citations"][0]["quote"]
    assert len(world.model.calls) == 2  # it was asked once more before anything was cut
