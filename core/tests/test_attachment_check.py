"""G-O18: every mail attachment passes a safety check before anything opens it, and what passes is read by the local model with its mail. Real hostile
files, built here; the real parser process. No network, no real mail."""

from __future__ import annotations

import io
import json
import zlib
from email.message import EmailMessage
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from test_gmail_mailbox import FIRST, NOW, Google, Keychain
from test_odt_search import _package

from atlas_core import attachment_check, attachment_review
from atlas_core.access import AllowAll
from atlas_core.attachment_review import read_attachments
from atlas_core.errors import CoreError
from atlas_core.gmail_mailbox import GmailMailbox, GmailSignIn
from atlas_core.insights import mail_cards
from atlas_core.mail import MailIndex
from atlas_core.source_watch import SourceWatchers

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


@pytest.fixture
def box():
    google = Google({FIRST: mail(("rent.docx", DOCX, office()), ("macro.docx", DOCX, office(("word/vbaProject.bin", b"x"))), body="Long. " * 900)})
    sign_in = GmailSignIn(Keychain(), transport=google)
    sign_in.keep("synthetic.apps.googleusercontent.com", "syntheticSecret", "syntheticRenewal")
    found = GmailMailbox(sign_in, transport=google)
    found.google = google
    return found


def test_the_morning_reading_has_the_attachment_and_only_the_meaning_is_kept(tmp_path, box):
    index = MailIndex(tmp_path / "mail.db", "ab" * 32, box, "mail", access=AllowAll())
    index.scan()
    index.run(10)
    assert "950.00" not in index.not_understood(1)[0][2]  # the owner's switch is off: no file is opened
    box.attachments_allowed = lambda: True
    source, version, text = index.not_understood(1)[0]
    assert len(text) <= 6_000 and "EUR 950.00" in text  # a long message leaves room for its files
    index.keep_understood(source, version, ("bill", "Rent for January", "2027-01-05", "950.00"))
    useful = index.list_useful()
    assert [(row["kind"], row["due"], row["amount"]) for row in useful] == [("bill", "2027-01-05", "950.00")]
    due = mail_cards({"state": "available", "items": useful})[1]  # INS-01: a bill that stands only in the attached file reaches the owner's cards
    assert (due["title"], due["value"], due["detail"]) == ("Next due", "2027-01-05", "Amount 950.00")
    assert index.unopened() == [{"name": "macro.docx", "reason": attachment_check.ACTIVE}]
    stored = " ".join(str(value) for row in index._conn.execute("SELECT * FROM msgs") for value in tuple(row))
    assert "The rent is" not in stored
    box.google.messages.clear()
    index.scan()
    assert index.unopened() == []  # gone with its mail


def test_one_huge_mail_does_not_stop_the_reading(tmp_path, box):
    box.attachments_allowed = lambda: True
    box.google.messages[FIRST] = mail(("big.pdf", "pdf", b"%PDF-1.7" + b"\x01" * 7_000_000))
    index = MailIndex(tmp_path / "mail.db", "ab" * 32, box, "mail", access=AllowAll())
    index.scan()
    assert index.run(10)["indexed_now"] == 1  # its sender, date and subject need no download of the files
    assert "Your rent" in index.not_understood(1)[0][2] and index.unopened()[0]["reason"] == "too_large"


def test_the_switch_is_the_owners_is_kept_and_belongs_to_mail_only(tmp_path):
    from datetime import UTC, datetime

    def watchers():
        return SourceWatchers(
            tmp_path,
            ["mail", "notes"],
            lambda _: True,
            lambda: datetime.fromtimestamp(NOW / 1000, UTC),
            tz=UTC,
            unopened={"mail": lambda: [{"name": "a.docm", "reason": "encrypted"}]},
        )

    first = watchers()
    assert first.reads_attachments("mail") and not first.reads_attachments("notes")
    row = next(r for r in first.configure({"watcher_id": "mail", "read_attachments": False})["watchers"] if r["watcher_id"] == "mail")
    assert row["attachments"] is False and row["unopened"] == [{"name": "a.docm", "reason": "encrypted"}]
    assert not watchers().reads_attachments("mail")
    assert json.loads((tmp_path / "watchers.json").read_text())["mail"].get("unopened") is None  # no file name outside the encrypted index
    for body in ({"watcher_id": "notes", "read_attachments": True}, {"watcher_id": "mail", "read_attachments": "yes"}):
        with pytest.raises(CoreError):
            first.configure(body)
