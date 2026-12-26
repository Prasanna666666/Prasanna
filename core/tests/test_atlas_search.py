"""Direct folder search (docs/REQUIREMENTS.md rows SRC-01, SRC-03, SRC-04). Synthetic data only."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from atlas_search import search


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "invoice.txt").write_text("Total due 1250.50 euro\nPaid on 2026-03-14\nBoiler service visit\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("# Plan\nBoiler service next month\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "greek.txt").write_text("Καλημέρα κόσμε\n", encoding="utf-8")
    return tmp_path


def pairs(result):
    return [(h.file, h.line) for h in result.hits]


def test_case_insensitive_all_words_any_order_with_exact_lines(folder):
    result = search(folder, "SERVICE boiler")
    assert result.state == "results"
    assert pairs(result) == [("invoice.txt", 3), ("notes.md", 2)]
    assert result.hits[0].excerpt == "Boiler service visit"  # verbatim, not rewritten


def test_every_word_must_be_present_in_the_same_line(folder):
    assert search(folder, "total paid").state == "no_results"  # both words exist, not on one line


def test_unicode_is_matched_case_insensitively(folder):
    assert pairs(search(folder, "καλημέρα")) == [("sub/greek.txt", 1)]
    assert pairs(search(folder, "ΚΌΣΜΕ")) == [("sub/greek.txt", 1)]


def test_empty_and_oversized_queries_are_refused(folder):
    assert search(folder, "   ").state == "refused"
    assert search(folder, "x" * 301).state == "refused"


def test_undecodable_file_is_reported_not_guessed(folder):
    (folder / "broken.txt").write_bytes(b"Boiler \xff\xfe service\n")
    result = search(folder, "boiler")
    assert "broken.txt" in result.unreadable
    assert all(h.file != "broken.txt" for h in result.hits)
    assert result.state == "partial"


def test_hidden_folders_and_unsupported_types_are_ignored(folder):
    (folder / ".secret.txt").write_text("boiler\n", encoding="utf-8")
    (folder / ".hidden").mkdir()
    (folder / ".hidden" / "a.txt").write_text("boiler\n", encoding="utf-8")
    (folder / "scan.pdf").write_bytes(b"%PDF boiler")
    assert [h.file for h in search(folder, "boiler").hits] == ["invoice.txt", "notes.md"]


def test_symbolic_links_are_not_followed(folder, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "elsewhere.txt"
    outside.write_text("boiler\n", encoding="utf-8")
    (folder / "link.txt").symlink_to(outside)
    assert all(h.file != "link.txt" for h in search(folder, "boiler").hits)


def test_an_oversized_file_is_skipped_and_reported(folder, monkeypatch):
    import atlas_search

    monkeypatch.setattr(atlas_search, "MAX_FILE_BYTES", 10)
    result = search(folder, "boiler")
    assert "invoice.txt" in result.skipped and not result.hits


def test_changes_on_disk_are_seen_at_the_next_search_with_nothing_stored(folder):
    assert search(folder, "boiler").state == "results"
    (folder / "invoice.txt").write_text("Nothing here\n", encoding="utf-8")
    assert [h.file for h in search(folder, "boiler").hits] == ["notes.md"]


def test_pdf_text_is_searched_per_page_and_reported_with_its_page(tmp_path):
    reportlab = pytest.importorskip("reportlab.pdfgen.canvas")
    pdf = reportlab.Canvas(str(tmp_path / "agreement.pdf"))
    pdf.drawString(72, 720, "Quarterly service agreement starts on 1 April.")
    pdf.showPage()
    pdf.drawString(72, 720, "Boiler service visit booked for 14 March.")
    pdf.save()
    result = search(tmp_path, "boiler service")
    assert [(h.file, h.line, h.where) for h in result.hits] == [("agreement.pdf", 2, "page")]
    assert result.hits[0].excerpt == "Boiler service visit booked for 14 March."


def test_a_pdf_without_a_text_layer_is_reported_unreadable_not_searched(tmp_path):
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    with (tmp_path / "scan.pdf").open("wb") as handle:
        writer.write(handle)
    result = search(tmp_path, "boiler")
    assert "scan.pdf" in result.unreadable and not result.hits


def test_a_damaged_pdf_is_reported_not_guessed(tmp_path):
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 boiler service but not a real file")
    result = search(tmp_path, "boiler")
    assert "broken.pdf" in result.unreadable and not result.hits


def test_word_text_is_searched_per_paragraph_and_a_damaged_file_is_reported(tmp_path):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("Quarterly agreement starts 1 April.")
    document.add_paragraph("Boiler service visit booked for 14 March.")
    document.save(str(tmp_path / "plan.docx"))
    (tmp_path / "damaged.docx").write_bytes(b"not a zip archive, boiler service")
    result = search(tmp_path, "boiler service")
    assert [(h.file, h.line, h.where) for h in result.hits] == [("plan.docx", 2, "paragraph")]
    assert "damaged.docx" in result.unreadable


def test_a_line_matches_only_when_every_word_is_on_it_independent_of_the_index(folder):
    """R12: accuracy is the R6 rule, checked against a plain reference, not against the Core index."""
    reference = [
        ("invoice.txt", 1),  # "Total due 1250.50 euro" has neither 'boiler' nor 'service'
    ]
    assert ("invoice.txt", 1) not in [(h.file, h.line) for h in search(folder, "boiler service").hits]
    assert [(h.file, h.line) for h in search(folder, "total euro").hits] == reference


def test_document_search_matches_whole_words_and_supports_complex_queries(tmp_path):
    from atlas_search import search

    (tmp_path / "a.txt").write_text("the rent is due\nthe current account\nboiler service and gas bill\nelectric invoice\n", encoding="utf-8")
    assert [h.excerpt for h in search(tmp_path, "rent").hits] == ["the rent is due"]  # "current" is not "rent"
    assert [h.excerpt for h in search(tmp_path, "boiler OR electric").hits] == [
        "boiler service and gas bill",
        "electric invoice",
    ]
    assert [h.excerpt for h in search(tmp_path, "(gas OR invoice) -electric").hits] == ["boiler service and gas bill"]
    assert [h.excerpt for h in search(tmp_path, '"gas bill"').hits] == ["boiler service and gas bill"]
    assert [h.excerpt for h in search(tmp_path, "cur*").hits] == ["the current account"]


@pytest.mark.parametrize(
    ("query", "reason"),
    [("boiler OR", "needs something after it"), ('"unclosed', "not closed"), ("(gas", "not closed"), ("   ", "Type a word")],
)
def test_a_malformed_document_search_is_refused_with_the_reason(tmp_path, query, reason):
    from atlas_search import search

    (tmp_path / "a.txt").write_text("gas\n", encoding="utf-8")
    result = search(tmp_path, query)
    assert result.state == "refused" and reason in result.reason and result.hits == []
