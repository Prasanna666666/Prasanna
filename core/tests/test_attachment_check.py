"""G-O18: every mail attachment passes a safety check before anything opens it, and what passes is read by the local model with its mail. Real hostile
files, built here; the real parser process. No network, no real mail."""

from __future__ import annotations

import io
import zlib
from email.message import EmailMessage
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from test_odt_search import _package

from atlas_core import attachment_check, attachment_review
from atlas_core.attachment_review import read_attachments

ODT = "vnd.oasis.opendocument.text"
DOCX = "vnd.openxmlformats-officedocument.wordprocessingml.document"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"



def office(*extra: tuple[str, bytes], text: str = "The rent is EUR 950.00 due 5 January 2027.") -> bytes:
    out = io.BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
        for name, data in extra:
            archive.writestr(name, data)
    return out.getvalue()



def pdf(inside: bytes = b"") -> bytes:
    return b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog " + inside + b" >>\nendobj\ntrailer << /Root 1 0 R >>\n%%EOF"



def packed(inside: bytes) -> bytes:
    data = zlib.compress(inside)
    return pdf() + b"\n9 0 obj\n<< /Type /ObjStm /Filter /FlateDecode /Length %d >>\nstream\n" % len(data) + data + b"\nendstream\nendobj"



def locked() -> bytes:
    raw = bytearray(office())
    at = raw.find(b"PK\x01\x02")
    raw[at + 8] |= 1
    return bytes(raw)


HOSTILE = {
    "program_named_pdf": (".pdf", b"MZ\x90\x00" + b"\x00" * 200, attachment_check.DISGUISED),
    "script_named_txt": (".txt", b"#!/bin/sh\nrm -rf ~\n", attachment_check.DISGUISED),
    "mac_program_named_csv": (".csv", b"\xcf\xfa\xed\xfe" + b"\x00" * 50, attachment_check.DISGUISED),
    "zip_named_txt": (".txt", office(), attachment_check.DISGUISED),
    "old_office_named_docx": (".docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 50, attachment_check.DISGUISED),
    "sheet_named_docx": (".xlsx", office(), attachment_check.DISGUISED),
    "macro": (".docx", office(("word/vbaProject.bin", b"Sub AutoOpen()")), attachment_check.ACTIVE),
    "activex": (".docx", office(("word/activeX/activeX1.xml", b"<x/>")), attachment_check.ACTIVE),
    "program_inside": (".docx", office(("word/media/setup.exe", b"MZ")), attachment_check.ACTIVE),
    "odt_macro": (".odt", _package("<text:p>x</text:p>", attachments=("Basic/Standard/Module1.xml",)), attachment_check.ACTIVE),
    "embedded_program": (".docx", office(("word/embeddings/oleObject1.bin", b"x")), attachment_check.EMBEDDED),
    "climbs_out": (".docx", office(("word/../../evil.xml", b"x")), attachment_check.DISGUISED),
    "bomb": (".docx", office(("word/big.xml", b"0" * 40_000_000)), attachment_check.BOMB),
    "small_bomb": (".docx", office(("word/big.xml", b"0" * 5_000_000)), attachment_check.BOMB),
    "locked": (".docx", locked(), attachment_check.LOCKED),
    "pdf_script": (".pdf", pdf(b"/OpenAction << /S /JavaScript /JS (app.alert(1)) >>"), attachment_check.ACTIVE),
    "pdf_script_spelled_oddly": (".pdf", pdf(b"/OpenAction << /S /J#61vaScript >>"), attachment_check.ACTIVE),
    "pdf_starts_a_program": (".pdf", pdf(b"/OpenAction << /S /Launch /F (cmd.exe) >>"), attachment_check.ACTIVE),
    "pdf_script_packed_away": (".pdf", packed(b"5 0 << /S /JavaScript /JS (x) >>"), attachment_check.ACTIVE),
    "pdf_list_bomb": (".pdf", packed(b"0" * 5_000_000), attachment_check.BOMB),
    "pdf_locked": (".pdf", pdf(b"/Encrypt 5 0 R"), attachment_check.LOCKED),
    "unknown_kind": (".exe", b"hello", attachment_check.DISGUISED),
}



def mail(*files: tuple[str, str, bytes], body: str = "Please see the attached file.") -> bytes:
    message = EmailMessage()
    message["From"], message["Subject"], message["Date"] = "Landlord <rent@example.test>", "Your rent", "Mon, 21 Dec 2026 09:00:00 +0100"
    message.set_content(body)
    for name, subtype, data in files:
        message.add_attachment(data, maintype="application", subtype=subtype, filename=name)
    return message.as_bytes()


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_file_is_refused(name):
    suffix, data, reason = HOSTILE[name]
    assert attachment_check.refusal(suffix, data) == reason


@pytest.mark.parametrize(
    ("suffix", "data"),
    [
        (".docx", office()),
        (".docx", office(("word/embeddings/Microsoft_Excel_Sheet1.xlsx", b"PK"))),  # the table behind a chart
        (".odt", _package("<text:p>Hello</text:p>")),
        (".pdf", pdf()),
        (".pdf", pdf(b"/Names << /EmbeddedFiles 3 0 R >>")),  # an e-invoice carries its data as a file; Atlas never opens it
        (".pdf", pdf() + b"\n4 0 obj\n<< /Length 9 >>\nstream\nab/JS (cd\nendstream\nendobj"),  # chance bytes in a picture are not a script
        (".csv", b"day,amount\n2027-01-05,950.00\n"),
        (".txt", b"The rent is due."),
    ],
)
def test_an_ordinary_file_passes(suffix, data):
    assert attachment_check.refusal(suffix, data) is None



def test_the_check_always_runs_first_and_a_refused_file_never_reaches_a_parser(monkeypatch):
    opened = []
    monkeypatch.setattr(attachment_review, "extract_binary", lambda *a: opened.append(a))
    monkeypatch.setattr(attachment_review, "EXTRACTORS", {})
    kinds = {".docx": ("a.docx", DOCX), ".pdf": ("a.pdf", "pdf"), ".odt": ("a.odt", ODT)}
    for suffix, data, _reason in HOSTILE.values():
        if suffix in kinds:
            name, subtype = kinds[suffix]
            words, unopened = read_attachments(mail((name, subtype, data)), 6_000, lambda: True)
            assert words == "" and len(unopened) == 1
    assert opened == []



def test_safe_files_are_read_and_the_others_are_named():
    raw = mail(
        ("rent.docx", DOCX, office()),
        ("macro.docx", DOCX, office(("word/vbaProject.bin", b"x"))),
        ("setup.exe", "octet-stream", b"MZ"),
        ("note.odt", ODT, _package("<text:p>Heating is included.</text:p>")),
    )
    words, unopened = read_attachments(raw, 6_000, lambda: True)
    assert "Attachment rent.docx:\nThe rent is EUR 950.00 due 5 January 2027." in words and "Heating is included." in words
    assert unopened == [("macro.docx", attachment_check.ACTIVE), ("setup.exe", "a_kind_atlas_does_not_open")]



def test_read_attachments_checks_parts_beyond_the_model_input_cap_and_images():
    from email.message import EmailMessage

    message = EmailMessage()
    message.set_content("Several attachments.")
    for index in range(5):
        message.add_attachment(f"safe-{index}".encode(), maintype="text", subtype="plain", filename=f"safe-{index}.txt")
    message.add_attachment(b"PK\x03\x04malicious", maintype="text", subtype="plain", filename="sixth.txt")
    raw = message.as_bytes()
    seen = []
    original_review = attachment_review.review_selected_attachment

    def review(selection, **kwargs):
        seen.append(selection.part)
        return original_review(selection, **kwargs)

    attachment_review.review_selected_attachment = review
    try:
        _words, unopened = read_attachments(raw, 6_000, lambda: True)
    finally:
        attachment_review.review_selected_attachment = original_review

    assert len(seen) == 6
    assert ("sixth.txt", attachment_check.DISGUISED) in unopened
