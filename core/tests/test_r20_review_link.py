"""R20 (UC-L05): a document citation in an Ask answer links to the owner review page, searching for its own words. Synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web as chat


def _answer(evidence_type, quote="Invoice total 14.72 EUR"):
    return {
        "answer": "The total is 14.72 EUR.",
        "citations": [{"quote": quote, "file_name": "invoice.pdf", "evidence": {"source_type": evidence_type, "locator": {"kind": "page", "page": 2}}}],
    }


def test_a_document_citation_links_to_the_review_page_with_its_own_words():
    html = chat._citations(_answer("documents"))
    assert "href='/attachments/review?q=Invoice+total+14.72+EUR'" in html
    assert "Review this page" in html


def test_a_citation_from_another_source_has_no_review_link():
    assert "Review this page" not in chat._citations(_answer("mail"))


def test_a_long_quote_is_cut_to_the_review_search_limit():
    html = chat._citations(_answer("documents", quote="word " * 100))
    link = html.split("href='/attachments/review?q=")[1].split("'")[0]
    assert len(link.replace("+", " ")) <= 200


def test_a_question_with_no_match_links_to_review_with_its_words():
    record = {"objective": "invoice total"}
    html = chat._unconfirmed_link(record)
    assert "href='/attachments/review?q=invoice+total'" in html


def test_without_a_question_the_review_link_is_still_shown_without_words():
    html = chat._unconfirmed_link({})
    assert "href='/attachments/review'" in html
