"""S3-C03 / UC-L04 / UC-L06: PDF pages and Word paragraphs as exact evidence; encrypted, corrupt, oversized and hostile files refused with a reason code, never a crash or a
hang; a changed file fails closed; and the owner can see which files could not be read, and why, without any name or content. Synthetic files only (built in memory)."""

from __future__ import annotations

import base64
import io
import json
import time
import zipfile
import zlib

import pytest
from conftest import KEY
from synthetic_files import docx, docx_xml, encrypted_pdf, pdf
from test_app import World
from test_documents import build, make
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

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
    assert f"Your parcel {PARA_SENTINEL} arrives Friday." in passage["text"]  # with the text around it (DECISIONS 60), as one exact stretch
    assert resolve(passage["evidence"], index) == passage["text"]
    source = index.get(passage["evidence"]["source_id"])
    paragraphs = [source.text[a:b] for a, b in source.blocks]  # one block each; the empty paragraph is no block
    assert paragraphs == ["Dear owner,", f"Your parcel {PARA_SENTINEL} arrives Friday.", "Regards.", "Cell alpha", "Cell beta"]
    [cell] = list(index.search("documents", "beta"))
    assert "Cell beta" in cell["text"] and resolve(cell["evidence"], index) == cell["text"]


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
    assert len(data) <= document_formats.MAX_BYTES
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
    index = make(tmp_path, {"huge.pdf": b"%PDF-1.4\n" + b"0" * (document_formats.MAX_DOCUMENT_BYTES + 1)})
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
        assert again._conn.execute("PRAGMA user_version").fetchone()[0] == documents.SCHEMA_VERSION == 6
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


def _mixed_text_and_graphics(scanned_pages: int = 1) -> bytes:
    import io

    import pypdf
    from pypdf.generic import DecodedStreamObject, NameObject

    source = pypdf.PdfReader(io.BytesIO(pdf([["Payment details with searchable text."], ["Signed close of report."]])))
    out = pypdf.PdfWriter()
    out.add_page(source.pages[0])
    for _ in range(scanned_pages):
        graphical = out.add_blank_page(width=612, height=792)
        stream = DecodedStreamObject()
        stream.set_data(b"10 10 100 100 re f")
        graphical[NameObject("/Contents")] = out._add_object(stream)
    out.add_page(source.pages[1])
    target = io.BytesIO()
    out.write(target)
    return target.getvalue()


def test_mixed_pdf_remains_incomplete_but_searchable_pages_are_cited_exactly(tmp_path):
    mixed = _mixed_text_and_graphics()
    index = make(tmp_path, {"scan.pdf": mixed, "plain.txt": "An ordinary memo."})
    report = build(index)
    assert report["failed_reasons"] == {"ocr_required": 1} and not report["complete"]
    assert report["searched"] == 1 and report["total"] == 2  # only the ordinary memo fully indexed
    [first] = list(index.search("documents", "payment details"))
    [last] = list(index.search("documents", "signed close"))
    assert first["evidence"]["locator"] == {"kind": "page", "page": 1}
    assert last["evidence"]["locator"] == {"kind": "page", "page": 3}
    assert resolve(first["evidence"], index) == first["text"]
    assert resolve(last["evidence"], index) == last["text"]
    with pytest.raises(CitationError):
        resolve({**last["evidence"], "locator": {"kind": "page", "page": 2}}, index)
    [row], truncated = index.unreadable()
    assert row["reason_code"] == "ocr_required"
    assert row["pages_needing_review"] == [2] and row["review_page_count"] == 1 and not truncated
    assert "scan.pdf" not in repr(row)
    index.close()
    reopened = DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=AllowAll())
    try:
        assert resolve(last["evidence"], reopened) == last["text"]
        build(reopened)
        assert reopened.unreadable()[0][0]["pages_needing_review"] == [2]
        # Replacing the original bytes immediately invalidates old excerpts, before the next scan.
        (tmp_path / "docs" / "scan.pdf").write_bytes(pdf([["Payment details."], ["Previously scanned total is 39 euros."], ["Signed close."]]))
        assert not list(reopened.search("documents", "signed close"))
        with pytest.raises(CitationError):
            resolve(last["evidence"], reopened)
        updated = build(reopened)
        assert updated["failed"] == 0 and not reopened.unreadable()[0]
        [hit] = list(reopened.search("documents", "previously scanned"))
        assert hit["evidence"]["locator"] == {"kind": "page", "page": 2}
    finally:
        reopened.close()


def _text_with_raster_objects() -> bytes:
    import io

    import pypdf
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject

    source = pypdf.PdfReader(io.BytesIO(pdf([["Readable amount."]] * 3)))
    output = pypdf.PdfWriter()
    image = DecodedStreamObject()
    image.set_data(b"\x00")
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    image_ref = output._add_object(image)
    form = DecodedStreamObject()
    form.set_data(b"/Im Do")
    form.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([NumberObject(x) for x in (0, 0, 1, 1)]),
            NameObject("/Resources"): DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Im"): image_ref})}),
        }
    )
    form_ref = output._add_object(form)
    for template, paint in zip(source.pages, (b"\n/Im Do", b"\n/Fm Do", b""), strict=True):
        page = output.add_page(template)
        page[NameObject("/Resources")].get_object()[NameObject("/XObject")] = DictionaryObject(
            {
                NameObject("/Im"): image_ref,
                NameObject("/Fm"): form_ref,
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(page.get_contents().get_data() + paint)
        page[NameObject("/Contents")] = output._add_object(stream)
    target = io.BytesIO()
    output.write(target)
    return target.getvalue()


@pytest.mark.parametrize(
    ("content", "query", "excerpt", "page", "review_pages"),
    [
        (_mixed_text_and_graphics, "signed close of report", "Signed close of report.", 3, [2]),
        (_text_with_raster_objects, "readable amount", "Readable amount.", 1, [1, 2]),
    ],
)
def test_signed_library_search_returns_text_layer_while_disclosing_incomplete_pdf(tmp_path, content, query, excerpt, page, review_pages):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        (world.docs / "synthetic-scan.pdf").write_bytes(content())
        world.runtime.fail = True  # Library must work without inference.
        core = world.build()
        call = _api(world, core)
        key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        lookup = {"query": query, "scope": ["documents"]}
        assert not call("POST", "/v1/library/search", lookup)["results"]
        world.enable(core, "documents")
        build(core.indexes["documents"])
        result = call("POST", "/v1/library/search", lookup)
        assert result["state"] == "partial" and not result["coverage"][0]["complete"]
        [match] = [row for row in result["results"] if excerpt in row["excerpt"] and row["locator"] == {"kind": "page", "page": page}]
        assert match["locator_kind"] == "page"
        assert not ({"path", "relative_path", "version_sha256"} & match.keys())
        [review] = call("GET", "/v1/index/unreadable")["files"]
        assert review["reason_code"] == "ocr_required" and review["pages_needing_review"] == review_pages
        core.designation.withdraw("documents", "signed-mixed-pdf-withdrawal")
        assert not call("POST", "/v1/library/search", lookup)["results"]
        assert not call("GET", "/v1/index/unreadable")["files"]
    finally:
        world.close()


def _word_with_skipped_content() -> bytes:
    import io
    import zipfile

    main = docx_xml(["Readablebody Unique paragraph."]).replace(
        b"</w:body>",
        b"<w:p><w:r><w:drawing/></w:r></w:p></w:body>",
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", main)
        archive.writestr("word/header1.xml", docx_xml(["This Mustnotappear material is not part of the readable body."]))
    return out.getvalue()


def test_mixed_word_document_keeps_exact_body_and_exposes_skipped_parts(tmp_path):
    payload = _word_with_skipped_content()
    index = make(tmp_path, {"mixed.docx": payload})
    report = build(index)
    assert report["failed_reasons"] == {"unread_document_parts": 1}
    assert (report["total"], report["searched"], report["complete"]) == (1, 0, False)
    [match] = list(index.search("documents", "Readablebody"))
    assert resolve(match["evidence"], index) == "Readablebody Unique paragraph."
    assert match["evidence"]["locator"] == {"kind": "block", "block": 0}
    assert not list(index.search("documents", "Mustnotappear"))
    [unreadable] = index.unreadable()[0]
    assert unreadable["reason_code"] == "unread_document_parts" and "mixed.docx" not in repr(unreadable)
    assert (tmp_path / "docs" / "mixed.docx").read_bytes() == payload


def test_reopening_legacy_word_index_requeues_only_derived_word_text(tmp_path):
    index = make(tmp_path, {"word.docx": docx(["Readablebody"]), "plain.txt": "Stillsearchable"})
    build(index)
    index._conn.execute("UPDATE meta SET value='0' WHERE key='word_coverage_v2'")
    index.close()
    reopened = make(tmp_path, {})
    try:
        assert not list(reopened.search("documents", "Readablebody"))
        assert list(reopened.search("documents", "Stillsearchable"))
        assert reopened.coverage()["pending"] == 1
        build(reopened)
        assert list(reopened.search("documents", "Readablebody"))
    finally:
        reopened.close()


def test_signed_library_search_discloses_unparsed_word_content_without_leaking_it(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        (world.docs / "synthetic-mixed.docx").write_bytes(_word_with_skipped_content())
        core = world.build()
        call = _api(world, core)
        key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.enable(core, "documents")
        build(core.indexes["documents"])
        result = call("POST", "/v1/library/search", {"query": "Readablebody", "scope": ["documents"]})
        assert result["state"] == "partial" and result["coverage"][0]["complete"] is False
        assert result["results"][0]["excerpt"] == "Readablebody Unique paragraph."
        triage = call("GET", "/v1/index/unreadable")
        assert triage["files"][0]["reason_code"] == "unread_document_parts"
        assert "Mustnotappear" not in repr(result) + repr(triage)
        assert not call("POST", "/v1/library/search", {"query": "Mustnotappear", "scope": ["documents"]})["results"]
        core.designation.withdraw("documents", "mixed-word-withdrawal")
        assert not call("GET", "/v1/index/unreadable")["files"]
    finally:
        world.close()


def test_pdf_flags_raster_on_pages_that_also_have_searchable_text(tmp_path):
    payload = _text_with_raster_objects()
    result = PdfExtractor().extract(payload)
    assert result.review_pages == (1, 2)  # indexed text, drawn image, drawn nested image, but not unused resource
    assert result.text.count("Readable amount.") == 3
    index = make(tmp_path, {"mixed.pdf": payload})
    report = build(index)
    assert not report["complete"] and report["failed_reasons"] == {"ocr_required": 1}
    [triage], _ = index.unreadable()
    assert triage["pages_needing_review"] == [1, 2]
    items = list(index.search("documents", "readable amount"))
    assert items and all(resolve(item["evidence"], index) == item["text"] for item in items)
    assert (tmp_path / "docs" / "mixed.pdf").read_bytes() == payload


def test_reopening_requeues_only_old_pdf_coverage_preserving_other_cached_text(tmp_path):
    index = make(tmp_path, {"mixed.pdf": _text_with_raster_objects(), "notes.txt": "Separate plain text."})
    build(index)
    index._conn.execute("UPDATE docs SET status='indexed',reason=NULL,review_pages=NULL WHERE rel_path='mixed.pdf'")
    index._conn.execute("DELETE FROM meta WHERE key='pdf_raster_coverage_v1'")
    index.close()
    reopened = DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=AllowAll())
    try:
        assert not list(reopened.search("documents", "readable amount"))
        assert len(list(reopened.search("documents", "separate plain text"))) == 1
        assert build(reopened)["failed_reasons"] == {"ocr_required": 1}
        assert reopened.unreadable()[0][0]["pages_needing_review"] == [1, 2]
    finally:
        reopened.close()


def _word_with_hidden_run() -> bytes:
    raw = docx_xml(["Visibleleaf paragraph."])
    return docx(
        document_xml=raw.replace(
            b"</w:body>",
            b"<w:p><w:r><w:t>89</w:t></w:r><w:r><w:rPr><w:vanish/></w:rPr><w:t>Officehidden sentinel</w:t></w:r><w:r><w:t>12</w:t></w:r></w:p></w:body>",
        )
    )


def test_word_hidden_inline_parts_do_not_leak_or_join_separated_numbers(tmp_path):
    payload = _word_with_hidden_run()
    index = make(tmp_path, {"hidden.docx": payload})
    report = build(index)
    assert report["failed_reasons"] == {"unread_document_parts": 1}
    [match] = index.search("documents", "Visibleleaf")
    assert resolve(match["evidence"], index) == "Visibleleaf paragraph."
    for query in ("Officehidden", "8912", "89", "12"):
        assert not list(index.search("documents", query))
    assert (index.scanner.root / "hidden.docx").read_bytes() == payload


def test_pdf_embedded_attachments_are_explicitly_outside_the_verified_text_layer(tmp_path):
    import io

    import pypdf

    reader = pypdf.PdfReader(io.BytesIO(pdf([["Visibleleaf balance is 17.50."]])))
    writer = pypdf.PdfWriter()
    writer.add_page(reader.pages[0])
    writer.add_attachment("never-read.txt", b"PrivatePDFEmbedded sentinel")
    output = io.BytesIO()
    writer.write(output)
    payload = output.getvalue()
    index = make(tmp_path, {"attachment.pdf": payload})
    report = build(index)
    assert report["failed_reasons"] == {"unread_document_parts": 1}
    [match] = index.search("documents", "Visibleleaf")
    assert resolve(match["evidence"], index) == "Visibleleaf balance is 17.50."
    assert not list(index.search("documents", "PrivatePDFEmbedded"))
    assert (index.scanner.root / "attachment.pdf").read_bytes() == payload


def test_mixed_text_and_vector_painting_still_needs_review(tmp_path):
    import io

    import pypdf
    from pypdf.generic import DecodedStreamObject, NameObject

    source = pypdf.PdfReader(io.BytesIO(pdf([["Visibleleaf balance is 17.50."]])))
    output = pypdf.PdfWriter()
    page = output.add_page(source.pages[0])
    mixed = DecodedStreamObject()
    mixed.set_data(page.get_contents().get_data() + b"\n10 10 m 20 20 l S")
    page[NameObject("/Contents")] = output._add_object(mixed)
    buffer = io.BytesIO()
    output.write(buffer)
    index = make(tmp_path, {"vector.pdf": buffer.getvalue()})
    assert build(index)["failed_reasons"] == {"ocr_required": 1}
    [match] = index.search("documents", "Visibleleaf")
    assert resolve(match["evidence"], index) == "Visibleleaf balance is 17.50."
    [detail] = index.unreadable()[0]
    assert detail["pages_needing_review"] == [1]


def test_owner_can_scan_one_listed_versioned_pdf_page_without_reopening_a_path(tmp_path, monkeypatch):
    import hashlib

    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        payload = _mixed_text_and_graphics()
        file = world.docs / "synthetic-indexed.pdf"
        file.write_bytes(payload)
        core = world.build()
        call = _api(world, core)
        key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.enable(core, "documents")
        build(core.indexes["documents"])
        [report] = call("GET", "/v1/index/unreadable")["files"]
        assert report["scan_version"] == hashlib.sha256(payload).hexdigest()
        assert report["pages_needing_review"] == [2]
        route = "/v1/index/unreadable/scan-input"
        selected = {"file_id": report["file_id"], "page": 2, "expected_version": report["scan_version"]}
        assert call("POST", route, selected | {"page": 1}, status=409)["code"] == "conflict"
        assert call("POST", route, selected | {"expected_version": "a" * 64}, status=409)["code"] == "conflict"
        monkeypatch.setattr(world.runtime, "complete", lambda *_a, **_kw: pytest.fail("the scan input is not a model turn"))
        reply = call("POST", route, selected)
        assert base64.b64decode(reply["pdf_bytes"], validate=True) == payload
        assert reply["page"] == 2 and reply["sha256"] == selected["expected_version"]
        assert "synthetic-indexed" not in repr(reply)
        original_reply = core.api._reply

        def revoke_on_wire(*args, **kwargs):
            result = original_reply(*args, **kwargs)
            if len(args) > 2 and args[2] == "UnreadableScanInput":
                core.designation.withdraw("documents", "synthetic-scan-revocation")
            return result

        monkeypatch.setattr(core.api, "_reply", revoke_on_wire)
        withheld = call("POST", route, selected, status=403)
        assert withheld["code"] == "source_denied" and "pdf_bytes" not in withheld
    finally:
        world.close()


def test_automatic_pdf_scan_can_be_searched_only_in_the_explicit_draft_view(tmp_path, monkeypatch):
    import hashlib

    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    payload = _mixed_text_and_graphics()
    (world.docs / "synthetic-automatic.pdf").write_bytes(payload)
    core = world.build()
    index = core.indexes["documents"]
    events = []
    word = "transcriptioncanary263"
    drafted = [{"text": word, "confidence": 0.96, "region": [0.1, 0.2, 0.4, 0.06]}]

    def recognize_pdf_page(data, page, yield_to):
        assert yield_to is not None and not yield_to()
        assert data == payload
        events.append(page)
        return drafted

    try:
        index._automatic_ocr = recognize_pdf_page
        call = _api(world, core)
        key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.enable(core, "documents")
        build(index)
        assert events == [2]
        listing = call("GET", "/v1/index/unreadable")
        [file] = listing["files"]
        assert word not in repr(listing)
        request = {"file_id": file["file_id"], "page": 2, "expected_version": hashlib.sha256(payload).hexdigest()}
        result = call("POST", "/v1/index/unreadable/scan-input", request)
        assert result["automatic_draft"] == drafted and events == [2]
        assert list(index.search("documents", word)) == []
        assert not call("POST", "/v1/library/search", {"query": word, "scope": ["documents"]})["results"]
        endpoint = "/v1/library/scan-drafts"
        assert call("POST", endpoint, {"query": word, "scope": ["documents"]})["drafts"] == [
            {
                "file_id": file["file_id"],
                "page": 2,
                "scan_version": request["expected_version"],
                "excerpt": word,
                "confidence": 0.96,
                "region": [0.1, 0.2, 0.4, 0.06],
                "draft_digest": hashlib.sha256(word.encode()).hexdigest(),  # UC-L05: the owner's confirmation is bound to this text
            }
        ]
        review = endpoint + "/review"
        change = request | {"draft_digest": hashlib.sha256(word.encode()).hexdigest(), "reviewed": True}
        assert call("POST", review, change | {"draft_digest": "9" * 64}, status=409)["code"] == "conflict"
        call("POST", review, change | {"text": "never accepted"}, status=400)
        assert call("POST", review, change, status=401, signed=False)["code"] == "unauthenticated"
        assert call("POST", review, change) == {"reviewed": True}
        assert call("POST", endpoint, {"query": word, "scope": ["documents"]})["drafts"][0]["reviewed"]
        [found] = call("POST", "/v1/library/search", {"query": word, "scope": ["documents"]})["results"]
        assert found["source_id"] != request["file_id"] and found["title"] == "Checked scan transcript"
        assert found["excerpt"] == word and found["locator"] == {"kind": "page", "page": 2}
        from conftest import request as task_request

        world.runtime.current = "ocr-fixture"
        world.runtime.scripts["ocr-fixture"] = {"mode": "honest_all", "lang": "en", "answer": word, "quotes": [word]}
        task = call("POST", "/v1/tasks", task_request(objective=f"Find {word}"), status=201)
        task_id = task["task_id"]
        assert core.service.run(task_id)["state"] == "completed"
        answer_route = f"/v1/tasks/{task_id}/answer"
        assert word in call("GET", answer_route)["answer"]
        citation = call("GET", f"/v1/tasks/{task_id}/citations/0")
        assert citation["location"] == {"kind": "reviewed_scan", "page": 2}
        reference = citation["evidence"]
        assert index.reveal_path(reference["source_id"], reference["version_sha256"]) == str(world.docs / "synthetic-automatic.pdf")
        wire = core.api._reply

        def uncheck_after_serialization(*args, **kwargs):
            result = wire(*args, **kwargs)
            if args[2] == "LibraryResult" and args[1]["results"]:
                assert call("POST", review, change | {"reviewed": False}) == {"reviewed": False}
            return result

        with monkeypatch.context() as scoped:
            scoped.setattr(core.api, "_reply", uncheck_after_serialization)
            suppressed = call("POST", "/v1/library/search", {"query": word, "scope": ["documents"]})
        assert suppressed["results"] == [] and suppressed["state"] == "partial_no_results"
        assert "reviewed" not in call("POST", endpoint, {"query": word, "scope": ["documents"]})["drafts"][0]
        assert not call("POST", "/v1/library/search", {"query": word, "scope": ["documents"]})["results"]
        withheld = call("GET", answer_route)
        assert word not in repr(withheld) and "answer_withheld" in withheld["limitations"]
        assert call("POST", review, change) == {"reviewed": True}
        assert index.get(reference["source_id"]) is None
        assert word not in repr(call("GET", answer_route))
        assert call("POST", endpoint, {"query": word, "scope": ["mail"]}, status=400)["code"] == "invalid_request"
        (world.docs / "synthetic-automatic.pdf").write_bytes(_three_pages())
        assert call("POST", review, change, status=409)["code"] == "conflict"
        assert not call("POST", endpoint, {"query": word, "scope": ["documents"]})["drafts"]
        changed_path = world.docs / "synthetic-automatic.pdf"
        changed_path.write_bytes(payload)
        assert not call("POST", "/v1/library/search", {"query": word, "scope": ["documents"]})["results"]
        build(index)
        assert "reviewed" not in call("POST", endpoint, {"query": word, "scope": ["documents"]})["drafts"][0]
        assert not call("POST", "/v1/library/search", {"query": word, "scope": ["documents"]})["results"]
        core.designation.withdraw("documents", "synthetic-automatic-ocr-withdrawal")
        refused = call("POST", "/v1/index/unreadable/scan-input", request, status=403)
        assert word not in repr(refused)
    finally:
        world.close()


def test_signed_owner_can_prepare_another_exact_page_without_erasing_earlier_approval(tmp_path):
    import hashlib

    from atlas_core.policy import PermissionRevoked

    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    payload = _mixed_text_and_graphics(scanned_pages=4)
    path = world.docs / "synthetic-continued.pdf"
    path.write_bytes(payload)
    core = world.build()
    index = core.indexes["documents"]
    events = []

    def recognize(data, page, checkpoint):
        assert data == payload and not checkpoint()
        events.append(page)
        return [{"text": f"preparedcanarypage{page}", "confidence": 0.96, "region": [0.1, 0.2, 0.4, 0.06]}]

    try:
        index._automatic_ocr = recognize
        call = _api(world, core)
        key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.enable(core, "documents")
        build(index)
        assert events == [2, 3, 4]
        [file] = call("GET", "/v1/index/unreadable")["files"]
        file_id, version = file["file_id"], hashlib.sha256(payload).hexdigest()
        scan = "/v1/index/unreadable/scan-input"
        review = "/v1/library/scan-drafts/review"
        selection = {"file_id": file_id, "expected_version": version}
        assert call("POST", scan, selection | {"page": 7, "prepare": True}, status=409)["code"] == "conflict"
        assert "automatic_draft" not in call("POST", scan, selection | {"page": 5})
        grant = core.access.grant_id("documents")
        with pytest.raises(PermissionRevoked):
            index.prepare_selected_ocr(file_id, 5, version, grant, lambda: True, lambda _: False)
        assert "automatic_draft" not in call("POST", scan, selection | {"page": 5})
        digest = hashlib.sha256(b"preparedcanarypage2").hexdigest()
        assert call("POST", review, selection | {"page": 2, "draft_digest": digest, "reviewed": True})["reviewed"]
        [first] = index.search("documents", "preparedcanarypage2")
        found = call("POST", scan, selection | {"page": 5, "prepare": True})
        assert found["automatic_draft"][0]["text"] == "preparedcanarypage5" and "reviewed" not in found
        assert events == [2, 3, 4, 5, 5]
        assert list(index.search("documents", "preparedcanarypage2")) == [first]
        assert list(index.search("documents", "preparedcanarypage5")) == []
        assert call("POST", scan, selection | {"page": 2})["reviewed"]
        assert call("POST", scan, selection | {"page": 5, "prepare": True}) == found
        assert events == [2, 3, 4, 5, 5]
        assert path.read_bytes() == payload
    finally:
        world.close()


def test_automatic_ocr_preempts_before_storing_a_partial_draft(tmp_path):
    from atlas_core.document_worker import ExtractionDeferred

    index = make(tmp_path, {"preempt.pdf": _mixed_text_and_graphics()})
    turns = []

    def interrupted(_data, _page, _yield_to):
        turns.append("started")
        raise ExtractionDeferred

    index._automatic_ocr = interrupted
    index.scan()
    outcome = index.run()
    assert turns == ["started"] and outcome["pending"] == 1
    assert index._conn.execute("SELECT ocr_candidates FROM docs").fetchone()[0] is None


def test_an_uncertain_scan_keeps_its_page_location_and_confidence_and_only_it_asks_for_a_better_copy(tmp_path):
    """UC-L05: OCR uncertainty keeps the page and location with a confidence; a better copy is requested only when needed."""
    index = make(tmp_path, {"two-scans.pdf": _mixed_text_and_graphics(scanned_pages=2)})
    lines = {
        2: [{"text": "clearscanline", "confidence": 0.96, "region": [0.1, 0.2, 0.5, 0.05]}],
        3: [{"text": "faintscanline", "confidence": 0.41, "region": [0.2, 0.6, 0.4, 0.04]}],
    }
    index._automatic_ocr = lambda _data, page, _yield_to=None: lines[page]
    build(index)
    [clear] = index.search_ocr_drafts("clearscanline")
    [faint] = index.search_ocr_drafts("faintscanline")
    assert (clear["page"], clear["confidence"], clear["region"]) == (2, 0.96, [0.1, 0.2, 0.5, 0.05])
    assert (faint["page"], faint["confidence"], faint["region"]) == (3, 0.41, [0.2, 0.6, 0.4, 0.04])
    assert "better_copy_needed" not in clear  # a confident page is never sent back for a rescan
    assert faint["better_copy_needed"] is True
    contracts.validate("DocumentOCRDrafts", {"drafts": [clear, faint]}, "1.1")
    with pytest.raises(Exception):  # noqa: B017 - the contract refuses a flag that is anything but true
        contracts.validate("DocumentOCRDrafts", {"drafts": [clear | {"better_copy_needed": False}]}, "1.1")


def test_turning_off_automatic_ocr_erases_draft_text_but_preserves_the_original_text_layer(tmp_path):
    from test_documents import reopen

    payload = _mixed_text_and_graphics()
    index = make(tmp_path, {"disable.pdf": payload})
    index._automatic_ocr = lambda *_: [{"text": "automaticdraftcanary", "confidence": 0.9, "region": [0, 0, 1, 1]}]
    build(index)
    stored = index._conn.execute("SELECT text,ocr_candidates FROM docs").fetchone()
    assert "automaticdraftcanary" in stored["ocr_candidates"]
    assert index._conn.execute("SELECT COUNT(*) FROM ocr_postings").fetchone()[0] == 1
    original = stored["text"]
    restarted = reopen(tmp_path, index)
    after = restarted._conn.execute("SELECT text,ocr_candidates FROM docs").fetchone()
    assert after["text"] == original and after["ocr_candidates"] is None
    assert restarted._conn.execute("SELECT COUNT(*) FROM ocr_postings").fetchone()[0] == 0


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_a_pdf_with_only_an_owner_password_is_read_and_a_user_password_is_refused(tmp_path, algorithm):
    import pypdf

    def locked(user):
        writer = pypdf.PdfWriter(clone_from=io.BytesIO(pdf([["Statement balance is 17.50."]])))
        writer.encrypt(user_password=user, owner_password="synthetic-owner", algorithm=algorithm)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    index = make(tmp_path, {"statement.pdf": locked(""), "locked.pdf": locked("synthetic-user")})
    out = build(index)  # through the confined parser: AES needs the cipher package to be readable there
    assert out["searched"] == 1 and out["failed_reasons"] == {"encrypted": 1}
    assert next(iter(index.search("documents", "statement balance")))["text"] == "Statement balance is 17.50."


def test_a_large_pdf_is_read_while_a_large_text_file_stays_oversized(tmp_path):
    padding = b"%" + b"0" * (document_formats.MAX_BYTES + 1) + b"\n"
    large = pdf([["Largefile amount 9.00."]]).replace(b"\n", b"\n" + padding, 1)
    index = make(tmp_path, {"large.pdf": large, "large.txt": "x" * (document_formats.MAX_BYTES + 1)})
    out = build(index)
    assert out["searched"] == 1 and out["failed_reasons"] == {"oversized": 1}


def test_entries_left_oversized_or_encrypted_are_queued_again_once(tmp_path):
    index = make(tmp_path, {"old.pdf": pdf([["Oldbank text."]]), "old.docx": docx(["Oldword text."]), "old.txt": "Oldnote"})
    build(index)
    index._conn.execute("UPDATE docs SET status='failed', reason='encrypted', text=NULL, blocks=NULL, content_sha=NULL WHERE rel_path='old.pdf'")
    index._conn.execute(
        "UPDATE docs SET status='failed', reason='oversized', text=NULL, blocks=NULL, content_sha=NULL WHERE rel_path IN ('old.docx','old.txt')"
    )
    index._conn.execute("DELETE FROM meta WHERE key LIKE 'large_and_owner_locked_v1_%'")
    index.close()
    reopened = make(tmp_path, {})
    try:
        assert reopened.coverage()["pending"] == 2  # the text file keeps its limit
        build(reopened)
        assert list(reopened.search("documents", "Oldbank")) and list(reopened.search("documents", "Oldword"))
    finally:
        reopened.close()


def test_pictures_do_not_count_toward_an_office_files_unpacked_text_bound():
    members = [zipfile.ZipInfo("ppt/media/image1.png"), zipfile.ZipInfo("ppt/slides/slide1.xml"), zipfile.ZipInfo("ppt/media/hidden.xml")]
    for member in members:
        member.file_size = 100
    assert document_formats._declared_xml(members) == 200
