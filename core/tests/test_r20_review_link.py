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


def test_conflicting_figures_show_each_source_its_value_its_date_and_the_authority():
    answer = {
        "conflicts": [
            {
                "field": "invoice total",
                "authority": "newer dated invoice",
                "figures": [
                    {"source_type": "documents", "exact_value": "14.72 EUR", "dated": "2026-12-01", "excerpt": "Total 14.72 EUR"},
                    {"source_type": "mail", "exact_value": "15.10 EUR", "excerpt": "Total <15.10>"},
                ],
            }
        ]
    }
    html = chat._conflicts(answer)
    assert "Sources disagree on invoice total" in html and "Authority: newer dated invoice" in html
    assert "14.72 EUR" in html and "dated 2026-12-01" in html and "15.10 EUR" in html
    assert "&lt;15.10&gt;" in html


def test_an_answer_without_conflicts_shows_no_conflict_block():
    assert chat._conflicts({"answer": "ok"}) == ""


def test_an_answer_with_no_citation_links_to_review_too(monkeypatch):
    record = {"objective": "boiler service date"}
    answer = {"answer": "No usable source was found for this question, so no answer was produced.", "citations": []}

    class Link:
        def task(self, task_id, kind):
            return answer if kind == "answer" else None

    html = chat._finished(Link(), "t1", record)
    assert "href='/attachments/review?q=boiler+service+date'" in html


def test_an_answer_with_a_citation_has_no_unconfirmed_link():
    record = {"objective": "invoice total"}
    answer = {"answer": "The total is 14.72 EUR.", "citations": [{"quote": "14.72 EUR", "evidence": {"source_type": "mail"}}]}

    class Link:
        def task(self, task_id, kind):
            return answer if kind == "answer" else None

    assert "awaiting" not in chat._finished(Link(), "t1", record) and "Recognised text from scanned pages" not in chat._finished(Link(), "t1", record)


def test_an_answer_names_its_model_by_id_and_role_only():
    answer = {
        "answer": "The total is 14.72 EUR.",
        "citations": [{"quote": "14.72 EUR", "evidence": {"source_type": "mail"}}],
        "model": {"model_id": "local-7b-test", "role": "primary", "runtime": "gguf", "route_reason": "primary_model"},
    }

    class Link:
        def task(self, task_id, kind):
            return answer if kind == "answer" else None

    html = chat._finished(Link(), "t1", {"objective": "invoice"})
    assert "Answered by model local-7b-test (role: primary)." in html
    assert "runtime" not in html and "gguf" not in html and "primary_model" not in html


def test_an_answer_without_a_model_shows_no_model_line():
    answer = {"answer": "No usable source was found.", "citations": []}

    class Link:
        def task(self, task_id, kind):
            return answer if kind == "answer" else None

    assert "Answered by model" not in chat._finished(Link(), "t1", {"objective": "x"})


def test_an_answer_shows_the_coverage_it_was_made_under_not_a_later_index():
    # UC-L26: the saved answer's own coverage is shown; a later index state (not in this answer) cannot change it
    answer = {
        "answer": "Partly answered from your notes.",
        "citations": [{"quote": "notes", "evidence": {"source_type": "documents"}}],
        "coverage": {
            "state": "indexing",
            "searched": 11,
            "total": 14,
            "pending": [],
            "failed": [],
            "as_of": "2026-12-23T10:00:00Z",
            "sources": [
                {"source_type": "photos", "state": "indexing", "searched": 2, "total": 5},
                {"source_type": "documents", "state": "complete", "searched": 9, "total": 9},
            ],
        },
    }

    class Link:
        def task(self, task_id, kind):
            return answer if kind == "answer" else {"state": "results", "results": [], "coverage": []}

    html = chat._finished(Link(), "t1", {"objective": "x"})
    assert "photos: not finished (2 of 5 checked)" in html
    assert "documents: not" not in html  # a complete source is not listed as a limit


def test_a_citation_quote_keeps_its_line_breaks_and_spacing():
    quote = "Line one\n  indented   line two"
    html = chat._citations({"citations": [{"quote": quote, "evidence": {"source_type": "documents", "locator": {"kind": "block", "block": 2}}}]})
    assert "white-space: pre-wrap" in html
    assert "Line one\n  indented   line two" in html  # verbatim, not collapsed to one line
    assert "block 2" in html


def test_a_search_only_excerpt_keeps_its_spacing_on_the_page():
    body = chat._found(
        {
            "state": "results",
            "results": [
                {"excerpt": "moonflower   stays\n  indented", "title": "moonflower.txt", "source_type": "documents", "locator": {"kind": "block", "block": 0}}
            ],
            "coverage": [],
        }
    )
    assert "white-space: pre-wrap" in body
    assert "moonflower   stays" in body  # runs of spaces are not collapsed by the page


def test_a_search_excerpt_keeps_line_breaks_and_tabs_but_not_other_control_characters():
    from atlas_core.service import _literal

    assert _literal("Line one\n\tindented   two\x01end", 100) == "Line one\n\tindented   two end"
    assert _literal("abcdef", 3) == "abc"
