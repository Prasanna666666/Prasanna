"""Portable ODS evidence: private signed Library and explicit exported attachment review."""

import base64
import hashlib
import io
from email.message import EmailMessage
from zipfile import ZipFile

import pytest
from test_presentation_documents import CLIENT, SETUP_CODE, World, _api, build

from atlas_core.attachment_review import SelectedAttachment, review_selected_attachment
from atlas_core.document_formats import ExtractionError, OdsExtractor
from atlas_core.document_worker import extract_binary

MIME = "vnd.oasis.opendocument.spreadsheet"
SCOPE = "urn:oasis:names:tc:opendocument:xmlns"
TAGS = " ".join(f'xmlns:{name}="{SCOPE}:{name}:1.0"' for name in ("office", "table", "text", "style"))


def pack(body, *, styles="", manifest=""):
    xml = io.BytesIO()
    with ZipFile(xml, "w") as archive:
        archive.writestr("mimetype", "application/" + MIME)
        archive.writestr("META-INF/manifest.xml", f'<m:manifest xmlns:m="{SCOPE}:manifest:1.0">{manifest}</m:manifest>')
        archive.writestr(
            "content.xml",
            f"<office:document-content {TAGS}>"
            f"<office:automatic-styles>{styles}</office:automatic-styles><office:body>"
            f"<office:spreadsheet>{body}</office:spreadsheet></office:body></office:document-content>",
        )
    return xml.getvalue()


def cell(contents, attributes='office:value-type="string"'):
    return f"<table:table-cell {attributes}><text:p>{contents}</text:p></table:table-cell>"


def row(contents, attributes=""):
    return f"<table:table-row {attributes}>{contents}</table:table-row>"


def sheet(contents, name="Trips", attributes=""):
    return f'<table:table table:name="{name}" {attributes}>{contents}</table:table>'


def fixture():
    blank_cols = '<table:table-cell table:number-columns-repeated="2"/>'
    blank_rows = row("", 'table:number-rows-repeated="2"')
    invoice = cell("Railorchid")
    amount = cell("49.50", 'office:value-type="float" office:value="49.50"')
    stale_formula = cell("untrustedcached", 'office:value-type="string" table:formula="of:=A1"')
    invisible_row = row(cell("private row"), 'table:style-name="hiddenrow"')
    hidden_sheet = sheet(row(cell("private sheet")), "Hidden", 'table:style-name="notshown"')
    column = '<table:table-column table:style-name="regularcol" table:number-columns-repeated="5"/>'
    regular_row = row(blank_cols + invoice + amount + stale_formula, 'table:style-name="regularrow"')
    styles = (
        '<style:style style:name="regularrow" style:family="table-row"><style:table-row-properties style:row-height="0.5cm"/></style:style>'
        '<style:style style:name="regularcol" style:family="table-column"><style:table-column-properties style:column-width="2cm"/></style:style>'
        '<style:style style:name="hiddenrow" style:family="table-row"><style:table-row-properties style:row-height="0cm"/></style:style>'
        '<style:style style:name="notshown" style:family="table"><style:table-properties table:display="false"/></style:style>'
    )
    return pack(sheet(column + blank_rows + invisible_row + regular_row) + hidden_sheet, styles=styles)


def test_signed_library_search_cites_row_and_cells_and_preserves_partial_coverage(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        file = world.docs / "expenses.ods"
        raw = fixture()
        file.write_bytes(raw)
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)

        def search(query):
            return call("POST", "/v1/library/search", {"query": query, "scope": ["documents"]})

        assert not search("Railorchid")["results"]
        world.enable(core, "documents")
        build(core.indexes["documents"])
        result = search("Railorchid")
        assert result["state"] == "partial" and not result["coverage"][0]["complete"]
        [found] = result["results"]
        assert found["excerpt"] == "[Trips!C4] Railorchid | [Trips!D4] 49.50"
        [review] = call("GET", "/v1/index/unreadable")["files"]
        assert (review["format"], review["reason_code"]) == ("ods", "unread_document_parts")
        for value in ("private row", "private sheet", "untrustedcached"):
            assert not search(value)["results"]

        assert file.read_bytes() == raw
        core.designation.withdraw("documents", "signed-ods-withdraw")
        assert not search("Railorchid")["results"]
    finally:
        world.close()


def test_explicit_exported_ods_attachment_keeps_cell_coordinates_without_evaluating_formulas():
    raw = fixture()
    assert extract_binary(".ods", raw).text == "[Trips!C4] Railorchid | [Trips!D4] 49.50"
    msg = EmailMessage()
    msg.set_content("Selected exported fixture.")
    msg.add_attachment(raw, maintype="application", subtype=MIME, filename="expenses.ods")
    message = msg.as_bytes()
    selected = SelectedAttachment(hashlib.sha256(message).hexdigest(), (1,))
    reply = review_selected_attachment(selected, read_message_snapshot=lambda: message, current_authority=lambda: True)
    assert reply.status == "partial_document_parts"
    assert reply.extracted is not None and reply.extracted.text == "[Trips!C4] Railorchid | [Trips!D4] 49.50"


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (pack(sheet(row(cell("not visible")), attributes='table:style-name="unknown"')), "unread_document_parts"),
        (pack(sheet(row(cell("not visible")), attributes='table:display="false"')), "unread_document_parts"),
        (pack(sheet('<table:table-column table:visibility="collapse"/>' + row(cell("not visible")))), "unread_document_parts"),
        (pack(sheet(row(cell("private repeat"), 'table:number-rows-repeated="7000000"'))), "oversized"),
        (pack(sheet(row(cell("duplicate"))) + sheet(row(cell("ambiguous")))), "corrupt"),
        (pack(sheet(row(cell("not visible"))), manifest="<m:encryption-data/>"), "encrypted"),
    ],
)
def test_untrusted_or_unreadable_ods_never_produces_a_passage(data, reason):
    with pytest.raises(ExtractionError, match=rf"^{reason}$"):
        OdsExtractor().extract(data)
