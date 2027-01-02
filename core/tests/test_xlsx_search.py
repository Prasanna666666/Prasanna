"""Literal Excel cells use the local document worker, not a spreadsheet evaluator."""

import io
from zipfile import ZipFile

import pytest
from conftest import KEY, request
from test_documents import world

from atlas_core.access import AllowAll
from atlas_core.document_formats import EXTRACTORS, ExtractionError
from atlas_core.document_worker import extract_binary
from atlas_core.documents import DocumentIndex
from atlas_core.errors import CoreError
from atlas_core.evidence import resolve

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _package(rows, *, extra_sheet="", extra_rel="", extra_xml="", sheet_extra="", link_strings=True, number_format=None):
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr(
            "xl/workbook.xml", f'<workbook xmlns="{_MAIN}" xmlns:r="{_DOC_REL}"><sheets><sheet name="Budget" r:id="main"/>{extra_sheet}</sheets></workbook>'
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{_PKG_REL}">'
            f'<Relationship Id="main" Type="{_DOC_REL}/worksheet" Target="worksheets/summary.xml"/>'
            + (f'<Relationship Id="strings" Type="{_DOC_REL}/sharedStrings" Target="sharedStrings.xml"/>' if link_strings else "")
            + (f'<Relationship Id="styles" Type="{_DOC_REL}/styles" Target="styles.xml"/>' if number_format is not None else "")
            + f"{extra_rel}</Relationships>",
        )
        archive.writestr("xl/worksheets/summary.xml", f'<worksheet xmlns="{_MAIN}">{sheet_extra}<sheetData>{rows}</sheetData></worksheet>')
        archive.writestr("xl/sharedStrings.xml", f'<sst xmlns="{_MAIN}"><si><r><t>Rail</t></r><r><t> fare</t></r></si></sst>')
        if extra_xml:
            archive.writestr("xl/worksheets/hidden.xml", f'<worksheet xmlns="{_MAIN}"><sheetData>{extra_xml}</sheetData></worksheet>')
        if number_format is not None:
            archive.writestr("xl/styles.xml", f'<styleSheet xmlns="{_MAIN}"><cellXfs><xf numFmtId="{number_format}"/></cellXfs></styleSheet>')
    return output.getvalue()


def test_workbook_saved_literal_cells_return_exact_cited_sheet_and_cell(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    raw = _package(
        '<row r="7"><c r="A7" t="s"><v>0</v></c><c r="B7"><v>29.50</v></c><c r="C7" t="inlineStr"><is><t>Ticket</t></is></c></row>',
        sheet_extra='<cols><col min="1" max="3" width="12"/></cols>',
    )
    (root / "travel.xlsx").write_bytes(raw)
    index = DocumentIndex(tmp_path / "search.db", KEY, root, "documents", access=AllowAll())
    try:
        index.scan()
        assert index.run()["complete"]
        (found,) = index.search("documents", "fare")
        assert resolve(found["evidence"], index) == "[Budget!A7] Rail fare | [Budget!B7] 29.50 | [Budget!C7] Ticket"
        assert "[Budget!B7] 29.50" in extract_binary(".xlsx", raw).text
        assert (root / "travel.xlsx").read_bytes() == raw
    finally:
        index.close()


def test_upgrade_requeues_previously_unsupported_workbooks_without_edit_or_rescan(tmp_path, monkeypatch):
    root = tmp_path / "input"
    root.mkdir()
    path = root / "travel.xlsx"
    original = _package('<row><c r="A1" t="s"><v>0</v></c></row>')
    path.write_bytes(original)
    db = tmp_path / "search.db"
    reader = EXTRACTORS[".xlsx"]
    monkeypatch.delitem(EXTRACTORS, ".xlsx")
    old = DocumentIndex(db, KEY, root, "documents", access=AllowAll())
    try:
        old.scan()
        assert old.unreadable()[0][0]["reason_code"] == "unsupported_format"
    finally:
        old.close()
    monkeypatch.setitem(EXTRACTORS, ".xlsx", reader)
    new = DocumentIndex(db, KEY, root, "documents", access=AllowAll())
    try:
        assert new.coverage()["pending"] == 1
        assert new.run()["complete"]
        (found,) = new.search("documents", "fare")
        assert resolve(found["evidence"], new) == "[Budget!A1] Rail fare"
        assert path.read_bytes() == original
    finally:
        new.close()


def test_ask_answers_from_a_workbook_row_with_a_checked_citation(tmp_path):
    source = _package('<row r="7"><c r="A7" t="s"><v>0</v></c><c r="B7"><v>29.50</v></c></row>')
    assistant, index = world(tmp_path, {"travel.xlsx": source})
    try:
        assistant.model.answer_text, assistant.model.quote = "The recorded rail fare is 29.50.", "29.50"
        task = assistant.run_new(request(["documents"], objective="what is the recorded rail fare"))
        answer = assistant.service.answer(task["task_id"])
        assert task["state"] in ("completed", "partially_completed")
        assert not answer["verification"]["citation_failures"]
        assert not answer["verification"]["unproven_figures"]
        (citation,) = answer["citations"]
        assert resolve(citation["evidence"], index) == "[Budget!A7] Rail fare | [Budget!B7] 29.50"
        assert assistant.service.passage(task["task_id"], 0)["why"]["checked"]
        assert "29.50" in answer["answer"]
        workbook = tmp_path / "idx" / "docs" / "travel.xlsx"
        workbook.write_bytes(_package('<row r="7"><c r="A7" t="s"><v>0</v></c><c r="B7"><v>49.50</v></c></row>'))
        with pytest.raises(CoreError) as changed:
            assistant.service.passage(task["task_id"], 0)
        assert changed.value.code in {"conflict", "source_denied"}
    finally:
        index.close()
        assistant.store.close()


def test_workbook_never_quotes_formula_caches_hidden_sheets_hidden_rows_or_external_refs():
    raw = _package(
        '<row><c r="A1" t="s"><v>0</v></c><c r="A2"><f>1+2</f><v>999</v></c><c r="A3" s="1"><v>43500</v></c></row>'
        '<row hidden="1"><c r="A4" t="inlineStr"><is><t>private row</t></is></c></row>',
        extra_sheet='<sheet name="Hidden" state="veryHidden" r:id="hidden"/><sheet name="Linked" r:id="remote"/>',
        extra_rel=(
            f'<Relationship Id="hidden" Type="{_DOC_REL}/worksheet" Target="worksheets/hidden.xml"/>'
            f'<Relationship Id="remote" Type="{_DOC_REL}/worksheet" TargetMode="External" Target="https://example.invalid/sheet.xml"/>'
        ),
        extra_xml='<row><c r="A1" t="inlineStr"><is><t>private workbook</t></is></c></row>',
    )
    result = extract_binary(".xlsx", raw)
    assert result.text == "[Budget!A1] Rail fare" and result.unread_document_parts


def test_workbook_does_not_quote_a_styled_serial_date_or_currency_as_a_plain_number():
    rows = '<row><c r="A1" t="s"><v>0</v></c><c r="A2"><v>45300</v></c></row>'
    assert "[Budget!A2] 45300" in extract_binary(".xlsx", _package(rows, number_format="0")).text
    for number_format in ("14", "164"):
        result = extract_binary(".xlsx", _package(rows, number_format=number_format))
        assert result.text == "[Budget!A1] Rail fare" and result.unread_document_parts


def test_workbook_does_not_attach_an_amount_from_a_mismatched_row_to_a_label():
    rows = '<row r="7"><c r="A7" t="s"><v>0</v></c><c r="B8"><v>45300</v></c></row>'
    result = extract_binary(".xlsx", _package(rows))
    assert result.text == "[Budget!A7] Rail fare" and result.unread_document_parts


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"not a workbook", "corrupt"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "encrypted"),
        (_package('<row><c r="A1" t="s"><v>444</v></c></row>'), "unread_document_parts"),
        (_package('<row><c r="A1" t="s"><v>0</v></c></row>', link_strings=False), "unread_document_parts"),
        (_package('<row><c r="A1"><v>1</v></c><c r="A1"><v>2</v></c></row>'), "corrupt"),
        (_package('<row><c r="A1"><v>1</v></c><c r="A1"><f>2+3</f><v>5</v></c></row>'), "corrupt"),
        (_package('<row><c r="A1"><v>550</v></c></row>', sheet_extra='<cols><col min="1" max="1" hidden="1"/></cols>'), "unread_document_parts"),
    ],
)
def test_workbook_refuses_unsafe_or_unreadable_content(raw, reason):
    with pytest.raises(ExtractionError, match=reason):
        extract_binary(".xlsx", raw)
