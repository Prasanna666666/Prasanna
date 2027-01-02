"""One bounded Office extractor; never resolve external paths or treat notes as visible slides."""

from __future__ import annotations

import base64
import hashlib
import io
import zipfile
from email.message import EmailMessage

import pytest
from test_app import World
from test_documents import build, make, reopen
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

from atlas_core import document_formats as fmt
from atlas_core.attachment_review import SelectedAttachment, review_selected_attachment
from atlas_core.evidence import CitationError, resolve


def _text(value: str, *, hidden: bool = False) -> str:
    return f'<p:sp><p:nvSpPr><p:cNvPr id="2" hidden="{str(hidden).lower()}"/></p:nvSpPr><p:txBody><a:p><a:r><a:t>{value}</a:t></a:r></a:p></p:txBody></p:sp>'


def _slide(shapes: str, *, shown: str = "1") -> str:
    return (
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" show="{shown}">'
        f"<p:cSld><p:spTree>{shapes}</p:spTree></p:cSld></p:sld>"
    )


def _deck(*, target: str = "slides/slide2.xml", mode: str = "", slide: str | None = None, duplicate: bool = False, extras: bool = True) -> bytes:
    present = "http://schemas.openxmlformats.org/presentationml/2006/main"
    relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml", f'<Types xmlns="{package}/content-types"><Override PartName="/ppt/presentation.xml" ContentType="{fmt._PPT_MAIN}"/></Types>'
        )
        z.writestr(
            "ppt/presentation.xml",
            f'<p:presentation xmlns:p="{present}" xmlns:r="{relationships}">'
            '<p:sldIdLst><p:sldId r:id="main"/><p:sldId r:id="backup"/></p:sldIdLst></p:presentation>',
        )
        z.writestr(
            "ppt/_rels/presentation.xml.rels",
            f'<Relationships xmlns="{package}/relationships">'
            f'<Relationship Id="main" Type="{relationships}/slide" Target="{target}" {mode}/>'
            f'<Relationship Id="backup" Type="{relationships}/slide" Target="slides/slide1.xml"/></Relationships>',
        )
        z.writestr("ppt/slides/slide2.xml", slide or _slide(_text("Budget confirmed 4412") + _text("NeverShownHiddenShapeMaple", hidden=True)))
        z.writestr("ppt/slides/slide1.xml", _slide(_text("NeverShownSlideCedar"), shown="0") if extras else _slide(_text("Second slide")))
        if extras:
            z.writestr("ppt/notesSlides/notesSlide1.xml", "NeverShownSpeakerNotesPine")
        if duplicate:
            with pytest.warns(UserWarning):
                z.writestr("ppt/slides/slide2.xml", _slide(_text("different")))
    return out.getvalue()


def test_only_visible_slide_text_is_searchable_and_old_citation_fails_after_edit(tmp_path):
    index = make(tmp_path, {"meeting.pptx": _deck()})
    assert build(index)["failed_reasons"] == {"unread_document_parts": 1}
    [passage] = list(index.search("documents", "confirmed"))
    assert resolve(passage["evidence"], index) == "Slide 1: Budget confirmed 4412"
    for hidden in ("NeverShownSlideCedar", "NeverShownSpeakerNotesPine", "NeverShownHiddenShapeMaple"):
        assert not list(index.search("documents", hidden))
    (tmp_path / "docs" / "meeting.pptx").write_bytes(_deck(slide=_slide(_text("Budget changed 5546"))))
    with pytest.raises(CitationError, match="unresolvable"):
        resolve(passage["evidence"], index)


@pytest.mark.parametrize(
    ("target", "mode", "duplicate"),
    [
        ("https://example.invalid/slide.xml", 'TargetMode="External"', False),
        ("../slides/slide2.xml", "", False),
        ("slides/slide2.xml", "", True),
    ],
)
def test_untrusted_or_ambiguous_relationship_never_produces_a_passage(target, mode, duplicate):
    with pytest.raises(fmt.ExtractionError, match=r"^corrupt$"):
        fmt.PptxExtractor().extract(_deck(target=target, mode=mode, duplicate=duplicate))


def test_xml_declaration_and_control_text_are_not_read():
    with pytest.raises(fmt.ExtractionError, match=r"^corrupt$"):
        fmt.PptxExtractor().extract(_deck(slide="<!DOCTYPE sld>" + _slide(_text("private"))))
    with pytest.raises(fmt.ExtractionError, match=r"^unread_document_parts$"):
        fmt.PptxExtractor().extract(_deck(slide=_slide(_text("misleading\u202etext"))))


def test_explicit_exported_attachment_uses_the_same_sampler_and_preserves_partial_status():
    msg = EmailMessage()
    msg.set_content("Selected exported fixture.")
    msg.add_attachment(
        _deck(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.presentationml.presentation",
        filename="meeting.pptx",
    )
    raw = msg.as_bytes()
    selected = SelectedAttachment(hashlib.sha256(raw).hexdigest(), (1,))
    reply = review_selected_attachment(selected, read_message_snapshot=lambda: raw, current_authority=lambda: True)
    assert reply.status == "partial_document_parts"
    assert reply.extracted is not None and reply.extracted.text == "Slide 1: Budget confirmed 4412"


def test_previously_unsupported_presentation_is_requeued_without_changing_original(tmp_path, monkeypatch):
    payload = _deck()
    with monkeypatch.context() as legacy:
        legacy.delitem(fmt.EXTRACTORS, ".pptx")
        index = make(tmp_path, {"meeting.pptx": payload})
        assert build(index)["unsupported"] == 1
    index = reopen(tmp_path, index)
    assert index.run()["failed_reasons"] == {"unread_document_parts": 1}
    assert (index.scanner.root / "meeting.pptx").read_bytes() == payload


def test_signed_library_search_discloses_partial_slides_and_respects_withdrawal(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        (world.docs / "synthetic-presentation.pptx").write_bytes(_deck())
        core = world.build()
        call = _api(world, core)
        key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        query = {"query": "Budget confirmed", "scope": ["documents"]}
        assert not call("POST", "/v1/library/search", query)["results"]
        world.enable(core, "documents")
        build(core.indexes["documents"])
        result = call("POST", "/v1/library/search", query)
        assert result["state"] == "partial"
        assert not result["coverage"][0]["complete"]
        [slide] = result["results"]
        assert slide["excerpt"] == "Slide 1: Budget confirmed 4412"
        [review] = call("GET", "/v1/index/unreadable")["files"]
        assert review["format"] == "pptx" and review["reason_code"] == "unread_document_parts"
        core.designation.withdraw("documents", "signed-slide-withdrawal")
        assert not call("POST", "/v1/library/search", query)["results"]
        assert not call("GET", "/v1/index/unreadable")["files"]
    finally:
        world.close()
