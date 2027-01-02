"""Every detail a document holds, read from synthetic files: file facts and counts for any document, and the document's own
properties for PDF, Word and OpenDocument files. A detail that cannot be read is left out, never an error. Synthetic data only."""

import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_core.document_details import document_details

CORE = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    b'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Synthetic lease</dc:title><dc:creator>Test Author</dc:creator>'
    b"<cp:revision>3</cp:revision></cp:coreProperties>"
)
APP = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
    b"<Application>Synthetic Office</Application><Pages>2</Pages><Words>140</Words></Properties>"
)


def _package(parts: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_file_facts_and_counts_are_there_for_any_document():
    details = document_details(".txt", b"one two three", "one two three", (), 1)
    assert details["extension"] == ".txt"
    assert details["size_bytes"] == "13"
    assert len(details["sha256"]) == 64
    assert details["words"] == "3" and details["characters"] == "13" and details["paragraphs"] == "1"
    assert "pages" not in details


def test_word_document_properties_come_from_its_package():
    raw = _package({"word/document.xml": b"<x/>", "docProps/core.xml": CORE, "docProps/app.xml": APP})
    details = document_details(".docx", raw, "", (), 0)
    assert details["core_title"] == "Synthetic lease"
    assert details["core_creator"] == "Test Author"
    assert details["core_revision"] == "3"
    assert details["app_application"] == "Synthetic Office"
    assert details["app_pages"] == "2" and details["app_words"] == "140"
    assert details["parts"] == "3"


def test_opendocument_properties_come_from_its_meta_part():
    meta = (
        b'<?xml version="1.0" encoding="UTF-8"?><office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        b'xmlns:dc="http://purl.org/dc/elements/1.1/"><office:meta><dc:title>Synthetic notes</dc:title></office:meta></office:document-meta>'
    )
    raw = _package({"content.xml": b"<x/>", "meta.xml": meta})
    assert document_details(".odt", raw, "", (), 0)["odf_title"] == "Synthetic notes"


def test_a_pdf_gives_its_info_fields_and_page_count():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Title": "Synthetic report", "/Author": "Test Author"})
    buffer = io.BytesIO()
    writer.write(buffer)
    details = document_details(".pdf", buffer.getvalue(), "", (1, 2), 0)
    assert details["pdf_pages"] == "2"
    assert details["pdf_title"] == "Synthetic report" and details["pdf_author"] == "Test Author"
    assert details["pages"] == "2"


def test_a_damaged_package_or_pdf_keeps_the_facts_it_has():
    details = document_details(".docx", b"PK not really a zip", "", (), 0)
    assert details["extension"] == ".docx" and "core_title" not in details
    assert document_details(".pdf", b"%PDF-broken", "", (), 0)["sha256"]
