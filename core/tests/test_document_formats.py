"""S3-C03 / UC-L04 / UC-L06: PDF pages and Word paragraphs as exact evidence; encrypted, corrupt, oversized and hostile files refused with a reason code, never a crash or a
hang; a changed file fails closed; and the owner can see which files could not be read, and why, without any name or content. Synthetic files only (built in memory)."""

from __future__ import annotations

import json
import time
import zlib

import pytest
from conftest import KEY
from synthetic_files import docx, docx_xml, encrypted_pdf, pdf
from test_documents import build, make

from atlas_core import contracts, document_formats, documents
from atlas_core.access import AllowAll
from atlas_core.document_formats import DocxExtractor, ExtractionError, PdfExtractor
from atlas_core.documents import DocumentIndex
from atlas_core.evidence import CitationError, resolve

PAGE_SENTINEL = "PDFPAGE-SENTINEL-4417"
PARA_SENTINEL = "DOCXPARA-SENTINEL-2290"
NAME_SENTINEL = "private-name-sentinel-6620"


def _three_pages() -> bytes:
    return pdf([["Cover page of the synthetic report."], [f"Payment reference {PAGE_SENTINEL} is due on 2026-03-14."], ["Closing page."]])


# ---- PDF: one page is the locator, and the cited span resolves to exactly that page's text -------------------------------------------------------------
def test_a_pdf_passage_is_cited_by_its_page_and_resolves_to_the_exact_text_on_that_page(tmp_path):
    index = make(tmp_path, {"report.pdf": _three_pages()})
    out = build(index)
    assert (out["searched"], out["failed"], out["unsupported"]) == (1, 0, 0)
    [passage] = list(index.search("documents", PAGE_SENTINEL))
    evidence = passage["evidence"]
    assert evidence["locator"] == {"kind": "page", "page": 2}
    contracts.validate("Locator", evidence["locator"], "1.1")
    assert PAGE_SENTINEL in passage["text"] and resolve(evidence, index) == passage["text"]
    cover = next(iter(index.search("documents", "cover")))
    assert cover["evidence"]["locator"] == {"kind": "page", "page": 1} and resolve(cover["evidence"], index) == cover["text"]
    wrong_page = {**evidence, "locator": {"kind": "page", "page": 3}}
    with pytest.raises(CitationError) as e:
        resolve(wrong_page, index)  # the right span under the wrong page fails: a page citation is checked against the page
    assert e.value.reason == "out_of_range"


def test_a_changed_pdf_or_docx_is_never_cited_from_its_old_text(tmp_path):
    index = make(tmp_path, {"report.pdf": _three_pages(), "notes.docx": docx(["Intro.", f"The code word is {PARA_SENTINEL}."])})
    build(index)
    pdf_ref = next(iter(index.search("documents", PAGE_SENTINEL)))["evidence"]
    docx_ref = next(iter(index.search("documents", PARA_SENTINEL)))["evidence"]
    (tmp_path / "docs" / "report.pdf").write_bytes(pdf([["Cover page."], [f"Payment reference {PAGE_SENTINEL} is due on 2026-04-30."], ["Closing page."]]))
    (tmp_path / "docs" / "notes.docx").write_bytes(docx(["Intro.", f"The code word is {PARA_SENTINEL} and more."]))
    for ref in (pdf_ref, docx_ref):
        with pytest.raises(CitationError) as e:
            resolve(ref, index)
        assert e.value.reason == "unresolvable"
    assert list(index.search("documents", PAGE_SENTINEL)) == [] and list(index.search("documents", PARA_SENTINEL)) == []


# ---- .docx: one paragraph is one block -------------------------------------------------------------------------------------------------------------
def test_a_docx_paragraph_is_one_block_and_resolves_exactly_including_table_cells(tmp_path):
    index = make(
        tmp_path, {"letter.docx": docx(["Dear owner,", "", f"Your parcel {PARA_SENTINEL} arrives Friday.", "Regards."], table=["Cell alpha", "Cell beta"])}
    )
    out = build(index)
    assert (out["searched"], out["failed"], out["unsupported"]) == (1, 0, 0)
    [passage] = list(index.search("documents", PARA_SENTINEL))
    assert passage["evidence"]["locator"] == {"kind": "block", "block": 1}  # the empty paragraph is no block
    assert passage["text"] == f"Your parcel {PARA_SENTINEL} arrives Friday." and resolve(passage["evidence"], index) == passage["text"]
    [cell] = list(index.search("documents", "beta"))
    assert cell["text"] == "Cell beta" and resolve(cell["evidence"], index) == "Cell beta"


def test_word_prohibits_document_type_declarations_independent_of_xml_encoding():
    document = docx_xml(["A synthetic paragraph."]).decode("utf-8")
    root = document.index("<w:document")
    with_declaration = document[:root] + "<!DOCTYPE document>" + document[root:]
    for encoding in ("utf-8", "utf-16"):
        with pytest.raises(ExtractionError) as error:
            DocxExtractor().extract(docx(document_xml=with_declaration.replace("UTF-8", encoding.upper()).encode(encoding)))
        assert error.value.reason == "corrupt"


def _zip_without_document() -> bytes:
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
    return out.getvalue()


# ---- refused with a reason code, never a crash, a hang or a partial read --------------------------------------------------------------------------
HOSTILE = {
    "locked.pdf": (lambda: encrypted_pdf([[f"Secret {PAGE_SENTINEL}"]]), "encrypted"),
    "garbage.pdf": (lambda: b"%PDF-1.7\n" + bytes(range(256)) * 20, "corrupt"),
    "truncated.pdf": (lambda: _three_pages()[:200], "corrupt"),
    "not-a-pdf.pdf": (lambda: b"MZ\x90\x00 an executable pretending", "corrupt"),
    "nested.pdf": (lambda: pdf([["x"]], extra_page_dict="/X " + "[" * 60_000), "corrupt"),
    "locked.docx": (lambda: b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600, "encrypted"),
    "zipcrypto.docx": (lambda: docx(["hidden"], encrypt_flag=True), "encrypted"),
    "random.docx": (lambda: bytes(range(256)) * 4, "corrupt"),
    "no-document-part.docx": (_zip_without_document, "corrupt"),
    "entity-bomb.docx": (
        lambda: docx(
            document_xml=b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><w:document xmlns:w="'
            + b'http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>'
        ),
        "corrupt",
    ),
    "bad-xml.docx": (lambda: docx(document_xml=b"<w:document><w:body><w:p>"), "corrupt"),
    "zip-bomb.docx": (lambda: docx(document_xml=docx_xml(["x"])[:-30] + b" " * (document_formats.MAX_TEXT_CHARS + 10) + docx_xml(["x"])[-30:]), "oversized"),
    "empty.pdf": (lambda: pdf([[]]), "unreadable"),
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_an_encrypted_corrupt_oversized_or_hostile_file_is_refused_with_its_reason_code(tmp_path, name):
    make_bytes, reason = HOSTILE[name]
    data = make_bytes()
    assert len(data) <= documents.MAX_BYTES
    index = make(tmp_path, {name: data, "fine.txt": "An ordinary readable note."})
    started = time.monotonic()
    out = build(index)
    assert time.monotonic() - started < 30  # bounded: a hostile file never holds the index up
    if name == "nested.pdf" and out["failed"] == 0:
        # 60,000 levels of nesting under a page key text extraction never needs: depending on the parser version it is refused as corrupt or the
        # key is never parsed and only the page's real text is read. Both are safe; nothing else may come out, and nothing may hang or crash.
        assert out["searched"] == 2 and out["pending"] == 0
        hits = [p for p in index.search("documents", "x") if p["evidence"]["locator"].get("kind") == "page"]
        assert all(p["text"].strip() == "x" for p in hits)
    else:
        assert out["searched"] == 1 and out["failed"] == 1 and out["pending"] == 0
        assert out["failed_reasons"] == {reason: 1}
    assert next(iter(index.search("documents", "ordinary")))["text"] == "An ordinary readable note."  # the rest of the folder is still read
    assert PAGE_SENTINEL not in json.dumps(out)


def test_a_file_above_the_size_limit_is_too_large_and_a_text_bomb_inside_a_pdf_is_oversized(tmp_path, monkeypatch):
    index = make(tmp_path, {"huge.pdf": b"%PDF-1.4\n" + b"0" * (documents.MAX_BYTES + 1)})
    assert build(index)["failed_reasons"] == {"oversized": 1}
    monkeypatch.setattr(document_formats, "MAX_TEXT_CHARS", 40)
    with pytest.raises(ExtractionError) as e:
        PdfExtractor().extract(pdf([["a" * 30], ["b" * 30]]))
    assert e.value.reason == "oversized"
    monkeypatch.setattr(document_formats, "MAX_PAGES", 2)
    monkeypatch.setattr(document_formats, "MAX_TEXT_CHARS", 10_000)
    with pytest.raises(ExtractionError) as e:
        PdfExtractor().extract(pdf([["a"], ["b"], ["c"]]))
    assert e.value.reason == "oversized"


def test_a_compressed_pdf_stream_that_inflates_past_the_limit_is_refused_not_read(monkeypatch):
    monkeypatch.setattr(document_formats, "MAX_TEXT_CHARS", 5_000)
    content = ("BT /F1 12 Tf 72 720 Td " + "(" + "A" * 20_000 + ") Tj ET").encode()
    packed = zlib.compress(content, 9)
    data = pdf([["placeholder"]]).replace(b"<< /Length ", b"<< /Filter /FlateDecode /Length ", 1)
    start = data.index(b"stream\n") + len(b"stream\n")
    end = data.index(b"\nendstream")
    old_len = str(end - start).encode()
    data = data[:start].replace(b"/Length " + old_len, b"/Length " + str(len(packed)).encode()) + packed + data[end:]
    with pytest.raises(ExtractionError) as e:
        PdfExtractor().extract(data)
    assert e.value.reason == "oversized"


def test_a_pdf_that_takes_too_long_is_refused_as_timeout_between_pages():
    limit = document_formats.EXTRACT_SECONDS
    ticks = iter([0.0, 1.0, limit + 1.0, limit + 2.0, limit + 3.0])
    with pytest.raises(ExtractionError) as e:
        PdfExtractor(clock=lambda: next(ticks)).extract(pdf([["one"], ["two"], ["three"]]))
    assert e.value.reason == "timeout"


def test_extractors_refuse_what_they_cannot_read_directly():
    for data, reason in ((b"PK\x03\x04 broken zip", "corrupt"), (docx(["x"], encrypt_flag=True), "encrypted")):
        with pytest.raises(ExtractionError) as e:
            DocxExtractor().extract(data)
        assert e.value.reason == reason


# ---- the index upgrade: schema 3 -> 4 adds page starts; a PDF it had judged unsupported is read at the next scan ------------------------------------------------
def test_a_schema_3_index_gains_page_starts_on_open_and_a_pdf_it_judged_unsupported_is_then_read_with_page_citations(tmp_path):
    index = make(tmp_path, {"report.pdf": _three_pages(), "a.txt": "A plain note."})
    build(index)
    conn = index._conn
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE docs SET status='unsupported', reason='unsupported_format', text=NULL, blocks=NULL, content_sha=NULL WHERE rel_path='report.pdf'")
    conn.execute("DELETE FROM postings WHERE key='report.pdf'")
    conn.execute("COMMIT")
    conn.execute("ALTER TABLE docs DROP COLUMN pages")  # as schema 3 left it
    conn.execute("PRAGMA user_version = 3")
    index.close()
    again = DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=AllowAll())
    try:
        assert again._conn.execute("PRAGMA user_version").fetchone()[0] == documents.SCHEMA_VERSION == 5
        assert "pages" in {r["name"] for r in again._conn.execute("PRAGMA table_info(docs)")}
        assert next(iter(again.search("documents", "plain")))["text"] == "A plain note."  # what was indexed survives the upgrade
        out = build(again)
        assert (out["searched"], out["unsupported"]) == (2, 0)
        [passage] = list(again.search("documents", PAGE_SENTINEL))
        assert passage["evidence"]["locator"] == {"kind": "page", "page": 2} and resolve(passage["evidence"], again) == passage["text"]
    finally:
        again.close()


# ---- triage: the owner can see which files could not be read and why, without names or content -------------------------------------------------------
def test_the_index_lists_each_unreadable_file_with_its_reason_code_and_no_name_or_content(tmp_path):
    files = {
        f"{NAME_SENTINEL}.pdf": encrypted_pdf([[f"Secret {PAGE_SENTINEL}"]]),
        "broken.docx": b"not a zip at all",
        "image.heic": b"\x00\x01binary",
        "ok.txt": "Readable.",
    }
    index = make(tmp_path, files, times={f"{NAME_SENTINEL}.pdf": 1_700_000_300, "broken.docx": 1_700_000_200, "image.heic": 1_700_000_100})
    build(index)
    items, more = index.unreadable()
    assert more is False
    assert [(i["format"], i["reason_code"]) for i in items] == [("pdf", "encrypted"), ("docx", "corrupt"), ("other", "unsupported_format")]
    assert items[0]["modified"] == "2023-11-14T22:18:20Z" and items[0]["file_id"] == documents.source_id_for(f"{NAME_SENTINEL}.pdf")
    contracts.validate("UnreadableFiles", {"files": [{"source_type": "documents", **i} for i in items], "truncated": more}, "1.1")
    text = json.dumps(items)
    assert NAME_SENTINEL not in text and PAGE_SENTINEL not in text and "broken" not in text
    limited, more = index.unreadable(limit=2)
    assert len(limited) == 2 and more is True


@pytest.mark.parametrize(
    "value",
    [
        {
            "files": [
                {
                    "source_type": "documents",
                    "file_id": "d0123456789",
                    "format": "pdf",
                    "reason_code": "encrypted",
                    "size_bytes": 1,
                    "modified": None,
                    "name": "x.pdf",
                }
            ],
            "truncated": False,
        },
        {
            "files": [
                {"source_type": "documents", "file_id": "d0123456789", "format": "pdf", "reason_code": "it is locked", "size_bytes": 1, "modified": None}
            ],
            "truncated": False,
        },
        {
            "files": [{"source_type": "documents", "file_id": "a/b.pdf", "format": "pdf", "reason_code": "encrypted", "size_bytes": 1, "modified": None}],
            "truncated": False,
        },
        {"files": [], "truncated": False, "note": "free text"},
        {"files": []},
    ],
)
def test_the_unreadable_files_contract_refuses_names_free_text_and_missing_fields(value):
    with pytest.raises(contracts.ContractError):
        contracts.validate("UnreadableFiles", value, "1.1")
