"""Local OpenDocument text: honest coverage and exact citations from a binary worker."""

from __future__ import annotations

import io
from zipfile import ZipFile

import pytest
from conftest import KEY

from atlas_core.access import AllowAll
from atlas_core.contracts import validate
from atlas_core.document_formats import ExtractionError, OdtExtractor
from atlas_core.document_worker import extract_binary
from atlas_core.documents import DocumentIndex
from atlas_core.evidence import resolve

_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_MANIFEST = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"


def _package(body, *, manifest="", attachments=(), leading="", mime="application/vnd.oasis.opendocument.text"):
    output = io.BytesIO()
    xml = (
        f'{leading}<office:document-content xmlns:office="{_OFFICE}" xmlns:text="{_TEXT}">'
        f"<office:body><office:text>{body}</office:text></office:body></office:document-content>"
    )
    with ZipFile(output, "w") as archive:
        archive.writestr("mimetype", mime)
        archive.writestr("META-INF/manifest.xml", f'<manifest:manifest xmlns:manifest="{_MANIFEST}">{manifest}</manifest:manifest>')
        archive.writestr("content.xml", xml)
        for path in attachments:
            archive.writestr(path, b"private embedded data")
    return output.getvalue()


def test_odt_worker_emits_exact_text_blocks_without_loading_links_or_styles():
    raw = _package('<text:h>Travel plan</text:h><text:p>Train<text:s text:c="2"/>fare: <text:span>40 EUR</text:span></text:p>')
    result = extract_binary(".odt", raw)
    assert result.text == "Travel plan\n\nTrain  fare: 40 EUR"
    assert not result.unread_document_parts
    assert [result.text[x:y] for x, y in result.blocks] == ["Travel plan", "Train  fare: 40 EUR"]


def test_odt_partial_index_retains_citations_without_presenting_hidden_or_joined_text(tmp_path):
    root = tmp_path / "documents"
    root.mkdir()
    raw = _package(
        "<text:p>Train fare: 40 EUR</text:p><text:p>89<office:annotation>Private annotation</office:annotation>12</text:p>"
        "<text:p>Hidden claim<text:hidden-paragraph/></text:p>"
        '<text:section text:display="none"><text:p>Do not index</text:p></text:section>',
        attachments=("styles.xml", "Pictures/local.png"),
    )
    (root / "ticket.odt").write_bytes(raw)
    index = DocumentIndex(tmp_path / "local.db", KEY, root, "documents", access=AllowAll())
    try:
        index.scan()
        assert not index.run()["complete"]
        rows, _ = index.unreadable()
        assert len(rows) == 1 and rows[0]["reason_code"] == "unread_document_parts" and rows[0]["format"] == "odt"
        validate("UnreadableFiles", {"files": [rows[0] | {"source_type": "documents"}], "truncated": False}, "1.1")
        index.scan()
        assert index.coverage()["pending"] == 0
        (found,) = index.search("documents", "fare")
        assert resolve(found["evidence"], index) == "Train fare: 40 EUR"
        for private in ("annotation", "hidden claim", "8912", "Do not index"):
            assert list(index.search("documents", private)) == []
        assert (root / "ticket.odt").read_bytes() == raw
    finally:
        index.close()


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (_package("<text:p>Encrypted</text:p>", manifest="<manifest:encryption-data/>"), "encrypted"),
        (_package("<text:p>Corrupt</text:p>", leading="<!DOCTYPE x>"), "corrupt"),
        (_package("<text:p>Wrong package</text:p>", mime="application/vnd.oasis.opendocument.spreadsheet"), "corrupt"),
        (_package('<text:p>Large<text:s text:c="20000000"/></text:p>'), "oversized"),
        (_package("<text:p><office:annotation>Unread</office:annotation></text:p>"), "unread_document_parts"),
        (b"not an archive", "corrupt"),
    ],
)
def test_odt_refuses_untrusted_or_unreadable_input_without_fabricating_a_passage(raw, reason):
    with pytest.raises(ExtractionError, match=reason):
        OdtExtractor().extract(raw)
