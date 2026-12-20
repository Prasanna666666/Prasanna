"""Packaged parser smoke test on an invented EMLX file, never the owner's Mail."""

from __future__ import annotations

import os
from collections.abc import Callable
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from atlas_core.access import AllowAll
from atlas_core.attachment_review import (
    AttachmentRefused,
    SelectedAttachment,
    SelectedMailReviewPort,
    bind_review_authority,
)
from atlas_core.macos import EmlxMailbox
from atlas_core.mail import MailIndex, source_id_for

_MESSAGE_ID = "<atlas-package-probe@example.invalid>"
_STAMP = 1_700_000_000


_ODF_NS = "urn:oasis:names:tc:opendocument:xmlns"
_OPEN_XML = "http://schemas.openxmlformats.org"
_DOC_REL = f"{_OPEN_XML}/officeDocument/2006/relationships"
_PKG = f"{_OPEN_XML}/package/2006"


def _zip_text(parts: dict[str, str]) -> bytes:
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        for name, body in parts.items():
            archive.writestr(name, body)
    return out.getvalue()


def _odf_attachment(kind: str) -> bytes:
    namespaces = (
        ("office", "office"),
        ("text", "text"),
        ("draw", "drawing"),
        ("table", "table"),
    )
    declared = " ".join(
        f'xmlns:{prefix}="{_ODF_NS}:{uri}:1.0"' for prefix, uri in namespaces
    )
    if kind == "presentation":
        children = "<draw:page><draw:frame><draw:text-box><text:p>Qualifyslide</text:p></draw:text-box></draw:frame></draw:page>"
    elif kind == "spreadsheet":
        children = (
            '<table:table table:name="Probe"><table:table-row><table:table-cell office:value-type="string">'
            "<text:p>Qualifycell</text:p></table:table-cell></table:table-row></table:table>"
        )
    elif kind == "text":
        children = "<text:p>Qualifyodt</text:p>"
    else:
        raise ValueError("Unsupported synthetic OpenDocument type.")
    return _zip_text(
        {
            "mimetype": "application/vnd.oasis.opendocument." + kind,
            "META-INF/manifest.xml": f'<m:manifest xmlns:m="{_ODF_NS}:manifest:1.0"/>',
            "content.xml": (
                f"<office:document-content {declared}><office:body>"
                f"<office:{kind}>{children}</office:{kind}></office:body></office:document-content>"
            ),
        }
    )


def _word_attachment() -> bytes:
    return _zip_text(
        {
            "[Content_Types].xml": f'<Types xmlns="{_PKG}/content-types"/>',
            "word/document.xml": (
                f'<w:document xmlns:w="{_OPEN_XML}/wordprocessingml/2006/main"><w:body>'
                "<w:p><w:r><w:t>Qualifyword</w:t></w:r></w:p></w:body></w:document>"
            ),
        }
    )


def _spreadsheet_attachment() -> bytes:
    spreadsheet = f"{_OPEN_XML}/spreadsheetml/2006/main"
    return _zip_text(
        {
            "xl/workbook.xml": (
                f'<workbook xmlns="{spreadsheet}" xmlns:r="{_DOC_REL}"><sheets>'
                '<sheet name="Probe" r:id="main"/></sheets></workbook>'
            ),
            "xl/_rels/workbook.xml.rels": (
                f'<Relationships xmlns="{_PKG}/relationships">'
                f'<Relationship Id="main" Type="{_DOC_REL}/worksheet" Target="worksheets/sheet.xml"/>'
                "</Relationships>"
            ),
            "xl/worksheets/sheet.xml": (
                f'<worksheet xmlns="{spreadsheet}"><sheetData><row r="1">'
                '<c r="A1" t="inlineStr"><is><t>Qualifyexcel</t></is></c>'
                "</row></sheetData></worksheet>"
            ),
        }
    )


def _slides_attachment() -> bytes:
    slides = f"{_OPEN_XML}/presentationml/2006/main"
    draw = f"{_OPEN_XML}/drawingml/2006/main"
    return _zip_text(
        {
            "[Content_Types].xml": (
                f'<Types xmlns="{_PKG}/content-types">'
                '<Override PartName="/ppt/presentation.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/></Types>'
            ),
            "ppt/presentation.xml": (
                f'<p:presentation xmlns:p="{slides}" xmlns:r="{_DOC_REL}">'
                '<p:sldIdLst><p:sldId r:id="main"/></p:sldIdLst></p:presentation>'
            ),
            "ppt/_rels/presentation.xml.rels": (
                f'<Relationships xmlns="{_PKG}/relationships">'
                f'<Relationship Id="main" Type="{_DOC_REL}/slide" Target="slides/slide1.xml"/></Relationships>'
            ),
            "ppt/slides/slide1.xml": (
                f'<p:sld xmlns:p="{slides}" xmlns:a="{draw}"><p:cSld><p:spTree>'
                '<p:sp><p:nvSpPr><p:cNvPr name="title"/></p:nvSpPr>'
                "<p:txBody><a:p><a:r><a:t>Qualifypower</a:t></a:r></a:p></p:txBody>"
                "</p:sp></p:spTree></p:cSld></p:sld>"
            ),
        }
    )


def _other_attachments() -> tuple[tuple[str, str, bytes, str, str], ...]:
    """Every supported text format besides TXT/PDF. Metadata and locators are asserted independently of the parser."""
    odf = "application/vnd.oasis.opendocument."
    ooxml = "application/vnd.openxmlformats-officedocument."
    return (
        (
            "probe.odp",
            odf + "presentation",
            _odf_attachment("presentation"),
            "Slide 1: Qualifyslide",
            "Qualifyslide",
        ),
        (
            "probe.ods",
            odf + "spreadsheet",
            _odf_attachment("spreadsheet"),
            "[Probe!A1] Qualifycell",
            "Qualifycell",
        ),
        (
            "probe.odt",
            odf + "text",
            _odf_attachment("text"),
            "Qualifyodt",
            "Qualifyodt",
        ),
        (
            "probe.docx",
            ooxml + "wordprocessingml.document",
            _word_attachment(),
            "Qualifyword",
            "Qualifyword",
        ),
        (
            "probe.xlsx",
            ooxml + "spreadsheetml.sheet",
            _spreadsheet_attachment(),
            "[Probe!A1] Qualifyexcel",
            "Qualifyexcel",
        ),
        (
            "probe.pptx",
            ooxml + "presentationml.presentation",
            _slides_attachment(),
            "Slide 1: Qualifypower",
            "Qualifypower",
        ),
        (
            "probe.md",
            "text/markdown",
            b"# Qualifymarkdown",
            "# Qualifymarkdown",
            "Qualifymarkdown",
        ),
        ("probe.csv", "text/csv", b"Qualifycsv,24.5", "Qualifycsv,24.5", "Qualifycsv"),
        (
            "probe.tsv",
            "text/tab-separated-values",
            b"Qualifytsv\t24.5",
            "Qualifytsv\t24.5",
            "Qualifytsv",
        ),
    )


def _fixture(point: Path, text: str, pdf: bytes) -> None:
    message = EmailMessage()
    message["Message-ID"] = _MESSAGE_ID
    message["From"] = "atlas-test@example.invalid"
    message["Subject"] = "Synthetic parser probe"
    message["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    message.set_content("The body of this invented message is independent.")
    message.add_attachment(
        text.encode(), maintype="text", subtype="plain", filename="probe.txt"
    )
    message.add_attachment(
        pdf, maintype="application", subtype="pdf", filename="probe.pdf"
    )
    message.add_attachment(
        b"<p>Not a supported attachment</p>",
        maintype="text",
        subtype="html",
        filename="refuse.html",
    )
    for filename, mime, content, _, _ in _other_attachments():
        maintype, subtype = mime.split("/", 1)
        message.add_attachment(
            content, maintype=maintype, subtype=subtype, filename=filename
        )
    message.set_boundary("atlas-qualification-boundary")
    data = message.as_bytes()
    point.write_bytes(
        str(len(data)).encode()
        + b"\n"
        + data
        + b"<?xml synthetic trailer not part of MIME?>"
    )
    os.utime(point, (_STAMP, _STAMP))


def _expect_refused(
    index: MailIndex,
    source: str,
    body: str,
    selection: SelectedAttachment,
    authority: Callable[[], bool],
    code: str,
) -> None:
    try:
        index.review_attachment(source, body, selection, authority)
    except AttachmentRefused as refused:
        if str(refused) == code:
            return
        raise RuntimeError("Unexpected refusal in synthetic Mail check.") from None
    raise RuntimeError("Synthetic Mail check failed to refuse a changed selection.")


def _check_checked_search(
    index: MailIndex, source: str, body: str, grants: dict[str, str]
) -> tuple[SelectedMailReviewPort, str]:
    def retain(observed: dict[str, str]) -> set[str]:
        return {name for name, value in observed.items() if grants.get(name) == value}

    port = SelectedMailReviewPort(index, "mail", "mail_attachment", grants.get, retain)
    owner = "synthetic-local-owner"
    review = port.request(
        "begin", owner, {"source_id": source, "expected_body": body}, lambda: True
    )
    ticket = review["ticket"]
    result = port.request(
        "search",
        owner,
        {"ticket": ticket, "paths": [[1], [5]], "query": "Qualify"},
        lambda: True,
    )
    expected = ["Qualifyreceipt total EUR 12.50.", "[Probe!A1] Qualifycell"]
    if (
        result["remaining"]
        or [part["path"] for part in result["parts"]] != [[1], [5]]
        or [hit["text"] for part in result["parts"] for hit in part["matches"]]
        != expected
        or not port.may_deliver(owner, ticket)
    ):
        raise RuntimeError(
            "The packaged Mail search did not return exact text only from the checked attachments."
        )
    pdf = port.request(
        "search",
        owner,
        {"ticket": ticket, "paths": [[2]], "query": "Synthetic Atlas PDF"},
        lambda: True,
    )
    if (
        pdf["remaining"]
        or len(pdf["parts"]) != 1
        or [(hit.get("page"), hit["text"]) for hit in pdf["parts"][0]["matches"]]
        != [(1, "Synthetic Atlas PDF")]
        or not port.may_deliver(owner, ticket)
    ):
        raise RuntimeError(
            "The packaged Mail search lost the selected PDF's original page number."
        )
    return port, ticket


def _check_fixture(index: MailIndex, point: Path, pdf: bytes) -> None:
    source = source_id_for(_MESSAGE_ID)
    grants = {"mail": "synthetic-body", "mail_attachment": "synthetic-review"}
    authority = bind_review_authority(
        "mail",
        "mail_attachment",
        grants.get,
        lambda prior: {
            name for name, value in prior.items() if grants.get(name) == value
        },
        lambda: True,
    )
    index.scan()
    if not index.run()["complete"]:
        raise RuntimeError("Synthetic Mail body was not indexed.")
    saved = index.get(source)
    if (
        saved is None
        or "Qualifyreceipt" in saved.text
        or "Synthetic Atlas PDF" in saved.text
    ):
        raise RuntimeError("Synthetic Mail reader did not isolate the body.")
    reviewed = index.review_attachment_choices(source, saved.version_sha256, authority)
    others = _other_attachments()
    names = [
        "probe.txt",
        "probe.pdf",
        "refuse.html",
        *(name for name, _, _, _, _ in others),
    ]
    if reviewed["choices"] != [
        {"path": [part], "name": name} for part, name in enumerate(names, 1)
    ]:
        raise RuntimeError(
            "Synthetic Mail list did not retain the expected inert part labels."
        )
    prohibited = SelectedAttachment(reviewed["message_sha256"], (3,))
    _expect_refused(
        index,
        source,
        saved.version_sha256,
        prohibited,
        authority,
        "attachment_unsupported_format",
    )
    text_part = SelectedAttachment(reviewed["message_sha256"], (1,))
    pdf_part = SelectedAttachment(reviewed["message_sha256"], (2,))
    text = index.review_attachment(source, saved.version_sha256, text_part, authority)
    document = index.review_attachment(
        source, saved.version_sha256, pdf_part, authority
    )
    if (
        text.extracted is None
        or text.extracted.text != "Qualifyreceipt total EUR 12.50."
    ):
        raise RuntimeError("Synthetic Mail text did not match the selected part.")
    if (
        document.extracted is None
        or "Synthetic Atlas PDF" not in document.extracted.text
        or document.scan_pages != (2,)
    ):
        raise RuntimeError(
            "Synthetic Mail PDF lost active parser coverage or page identity."
        )
    for part, (name, _, _, expected, _) in enumerate(others, 4):
        selected = SelectedAttachment(reviewed["message_sha256"], (part,))
        checked = index.review_attachment(
            source, saved.version_sha256, selected, authority
        )
        if checked.extracted is None or checked.extracted.text != expected:
            raise RuntimeError(
                f"Synthetic Mail file {name} lost its expected exact evidence."
            )
    if any(
        list(index.search("mail", word))
        for word in ("Qualifyreceipt", "PDF", *(token for _, _, _, _, token in others))
    ):
        raise RuntimeError("Selected attachment entered the ordinary Mail search.")
    port, ticket = _check_checked_search(index, source, saved.version_sha256, grants)
    _fixture(point, "Qualifyreceipt total EUR 18.50.", pdf)
    _expect_refused(
        index,
        source,
        saved.version_sha256,
        text_part,
        authority,
        "attachment_message_changed",
    )
    grants["mail_attachment"] = "synthetic-replacement"
    _expect_refused(
        index,
        source,
        saved.version_sha256,
        text_part,
        authority,
        "attachment_permission_changed",
    )
    if port.may_deliver("synthetic-local-owner", ticket):
        raise RuntimeError(
            "The packaged Mail search could still deliver after grant replacement."
        )


def check_attachment_fixture(pdf: bytes) -> None:
    """Fail the package's smoke test if its Mail adapter or its selected binary parsers regresses."""
    with TemporaryDirectory(prefix="atlas-emlx-check-") as directory:
        root = Path(directory)
        point = root / "synthetic-mail/Inbox.mbox/Messages/1.emlx"
        point.parent.mkdir(parents=True, mode=0o700)
        _fixture(point, "Qualifyreceipt total EUR 12.50.", pdf)
        index = MailIndex(
            root / "smoke.db",
            "synthetic-mail-qualification-key",
            EmlxMailbox(root / "synthetic-mail"),
            "mail",
            access=AllowAll(),
        )
        try:
            _check_fixture(index, point, pdf)
        finally:
            index.close()
