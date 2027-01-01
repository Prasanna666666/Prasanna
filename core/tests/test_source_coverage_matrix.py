"""Portable signed source integrity evidence for every supported document format."""

from __future__ import annotations

import base64
import io
import zipfile

from synthetic_files import docx, pdf
from test_app import World
from test_document_formats import _word_with_hidden_run
from test_documents import build
from test_first_use_workflow import CLIENT, SETUP_CODE, _api
from test_odp_search import _deck as odp
from test_odp_search import _frame as odp_frame
from test_odp_search import _mixed as partial_odp
from test_ods_search import cell, row, sheet
from test_ods_search import fixture as partial_ods
from test_ods_search import pack as ods
from test_odt_search import _package as odt
from test_presentation_documents import _deck, _slide, _text
from test_xlsx_search import _package as workbook

from atlas_core.document_formats import EXTRACTORS
from atlas_core.evidence import resolve


def _complete_formats() -> dict[str, tuple[bytes, str, str]]:
    return {
        "selected.txt": (b"Plainclover at 41.00 EUR.", "Plainclover", "Plainclover at 41.00 EUR."),
        "selected.md": (b"**Markdowncedar** at 42.00 EUR.", "Markdowncedar", "**Markdowncedar** at 42.00 EUR."),
        "selected.csv": (b"Csvspruce,43.00,EUR\n", "Csvspruce", "Csvspruce,43.00,EUR"),
        "selected.tsv": (b"Tsvlarch\t44.00\tEUR\n", "Tsvlarch", "Tsvlarch\t44.00\tEUR"),
        "selected.docx": (docx(["Wordpine at 45.00 EUR."]), "Wordpine", "Wordpine at 45.00 EUR."),
        "selected.odt": (odt("<text:p>Odtwillow at 46.00 EUR.</text:p>"), "Odtwillow", "Odtwillow at 46.00 EUR."),
        "selected.xlsx": (
            workbook('<row r="7"><c r="A7" t="inlineStr"><is><t>Sheetorchid</t></is></c><c r="B7"><v>47.00</v></c></row>'),
            "Sheetorchid",
            "[Budget!A7] Sheetorchid | [Budget!B7] 47.00",
        ),
        "selected.pptx": (
            _deck(slide=_slide(_text("Slideaspen at 49.00 EUR.")), extras=False),
            "Slideaspen",
            "Slide 1: Slideaspen at 49.00 EUR.\n\nSlide 2: Second slide",
        ),  # search returns the text around a match (DECISIONS 60)
        "selected.odp": (odp(f"<draw:page>{odp_frame('Odpmaple at 51.00 EUR.')}</draw:page>"), "Odpmaple", "Slide 1: Odpmaple at 51.00 EUR."),
        "selected.ods": (ods(sheet(row(cell("Odsmagnolia")))), "Odsmagnolia", "[Trips!A1] Odsmagnolia"),
        "selected.pdf": (pdf([["Pdfelm at 48.00 EUR."]]), "Pdfelm", "Pdfelm at 48.00 EUR."),
        "selected.ics": (ICS, "Icsjuniper", "BEGIN:VTODO\nSUMMARY:Icsjuniper renewal\nDUE:20261105\nEND:VTODO"),
        "selected.qif": (b"!Type:Bank\nD10/03/26\nT-4.50\nPCafe Qifhazel\n^\n", "Qifhazel", "!Type:Bank\nD10/03/26\nT-4.50\nPCafe Qifhazel\n"),
        "selected.ofx": (OFX, "Ofxrowan", "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261003<TRNAMT>-4.50<NAME>Ofxrowan</STMTTRN>"),
        "selected.xml": (_health("BodyMass", "kg", "71.2"), "Mass", "2026-10-01 08:00:00 +0000 Body Mass 71.2 kg"),
        "selected.zip": (_health_zip(_health("StepCount", "count", "8042")), "Step", "2026-10-01 08:00:00 +0000 Step Count 8042 count"),
    }


ICS = b"BEGIN:VCALENDAR\nBEGIN:VTODO\nSUMMARY:Icsjuniper renewal\nDUE:20261105\nEND:VTODO\nEND:VCALENDAR\n"
OFX = b"<OFX><BANKTRANLIST><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261003<TRNAMT>-4.50<NAME>Ofxrowan</STMTTRN></BANKTRANLIST></OFX>"


def _health(kind: str, unit: str, value: str) -> bytes:
    """A synthetic Apple Health export.xml with one record (the bank, calendar and health formats join the matrix, DOC-06)."""
    return (
        f'<?xml version="1.0"?><HealthData><Record type="HKQuantityTypeIdentifier{kind}" unit="{unit}" value="{value}" '
        'startDate="2026-10-01 08:00:00 +0000"/></HealthData>'
    ).encode()


def _health_zip(export: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("apple_health_export/export.xml", export)
    return buffer.getvalue()


def _partial_files() -> dict[str, bytes]:
    return {
        "hidden.docx": _word_with_hidden_run(),
        "formula.xlsx": workbook('<row r="7"><c r="A7" t="inlineStr"><is><t>Visibleformula</t></is></c><c r="B7"><f>98+765</f><v>863</v></c></row>'),
        "embedded.odt": odt("<text:p>Visibleodtpart</text:p>", attachments=("Pictures/image.png",)),
        "mixed.pptx": _deck(slide=_slide(_text("Visibleslideonly"))),
        "mixed.odp": partial_odp(),
        "mixed.ods": partial_ods(),
        "corrupt.txt": b"\xff\xfe",
        "unsupported.7z": b"PrivateUnsupportedSentinel",
    }


def test_signed_library_and_restart_keep_exact_quotes_and_never_report_unprocessed_parts_complete(tmp_path):
    complete = _complete_formats()
    incomplete = _partial_files()
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        for path in world.docs.glob("*"):
            path.unlink()  # this is World’s disposable synthetic fixture folder
        assert {name[name.rfind(".") :] for name in complete} == set(EXTRACTORS)
        originals = {name: parts[0] for name, parts in complete.items()}
        for name, contents in originals.items():
            (world.docs / name).write_bytes(contents)
        core = world.build()
        call = _api(world, core)
        public = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.enable(core, "documents")
        build(core.indexes["documents"])

        def search(query: str):
            return call("POST", "/v1/library/search", {"query": query, "scope": ["documents"]})

        def exact_complete_quotes(state, expected):
            for _, term, text in complete.values():
                result = search(term)
                assert result["state"] == state
                assert result["coverage"] == [expected]
                assert [hit["excerpt"] for hit in result["results"]] == [text]  # SRC-03: the excerpt is the passage as the document has it
                [hit] = result["results"]
                [original] = core.indexes["documents"].search("documents", term)
                assert original["evidence"]["source_id"] == hit["source_id"]
                assert resolve(original["evidence"], core.indexes["documents"]) == text

        exact_complete_quotes("results", {"source_type": "documents", "total": len(complete), "searched": len(complete), "complete": True})
        assert search("synthetictermnotfound")["state"] == "no_results"
        for name, contents in incomplete.items():
            (world.docs / name).write_bytes(contents)
        originals.update(incomplete)
        build(core.indexes["documents"])
        assert core.close()
        core = world.build()
        call = _api(world, core)
        index = core.indexes["documents"]
        assert not index.coverage()["complete"] and index.coverage()["searched"] == len(complete)
        exact_complete_quotes("partial", {"source_type": "documents", "total": len(originals), "searched": len(complete), "complete": False})
        for term in (
            "Officehidden",
            "863",
            "NeverShownSlideCedar",
            "NeverShownSpeakerNotesPine",
            "PrivateUnsupportedSentinel",
            "synthetictermnotfound",
            "privatehide",
            "privatenote",
            "untrustedcached",
        ):
            result = search(term)
            assert result["state"] == "partial_no_results" and result["results"] == []
        for term in ("Visibleleaf", "Visibleformula", "Visibleodtpart", "Visibleslideonly", "Ticket confirmed", "Railorchid"):
            assert search(term)["state"] == "partial"
        triage = call("GET", "/v1/index/unreadable")
        assert sorted(row["reason_code"] for row in triage["files"]) == sorted(
            [
                *["unread_document_parts"] * 6,
                "corrupt",
                "unsupported_format",
            ]
        )
        assert all(name not in repr(triage) for name in incomplete)
        assert all((world.docs / name).read_bytes() == contents for name, contents in originals.items())
        core.designation.withdraw("documents", "remove-portable-matrix-grant")
        assert search("Plainclover")["state"] == "denied"
        assert not call("GET", "/v1/index/unreadable")["files"]
        assert all((world.docs / name).read_bytes() == contents for name, contents in originals.items())
    finally:
        world.close()
