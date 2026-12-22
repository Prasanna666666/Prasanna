"""Exported Reminders (.ics) and bank, health and calendar files as mail attachments and as documents. Apple Notes and Reminders are
read from files the owner exports; no native Apple access is used (MAC-DROP-02, DECISIONS.md 23 Dec 2026). Synthetic data only."""

import hashlib
import io
import zipfile
from email.message import EmailMessage

import pytest
from test_bank_and_health_formats import HEALTH, OFX, QIF

from atlas_core.attachment_review import AttachmentRefused, SelectedAttachment, review_selected_attachment
from atlas_core.document_formats import EXTRACTORS

ICS = b"BEGIN:VCALENDAR\nBEGIN:VTODO\nSUMMARY:Renew passport\nDUE:20261105\nEND:VTODO\nBEGIN:VTODO\nSUMMARY:Pay boiler service\nEND:VTODO\nEND:VCALENDAR\n"


def _mail(name, content, kind, subtype):
    message = EmailMessage()
    message["Subject"] = "Synthetic attachment"
    message.set_content("The message, not the attachment.")
    message.add_attachment(content, maintype=kind, subtype=subtype, filename=name)
    return message.as_bytes()


def _review(raw):
    chosen = SelectedAttachment(hashlib.sha256(raw).hexdigest(), (1,))
    return review_selected_attachment(chosen, read_message_snapshot=lambda: raw, current_authority=lambda: True)


def test_each_reminder_is_one_block():
    result = EXTRACTORS[".ics"].extract(ICS)
    assert [result.text[a:b].splitlines()[1] for a, b in result.blocks] == ["SUMMARY:Renew passport", "SUMMARY:Pay boiler service"]


@pytest.mark.parametrize(
    "name,content,kind,subtype",
    [
        ("march.qif", QIF, "application", "qif"),
        ("april.ofx", OFX, "application", "x-ofx"),
        ("reminders.ics", ICS, "text", "calendar"),
        ("export.xml", HEALTH, "application", "xml"),
    ],
)
def test_a_text_or_health_attachment_of_a_supported_type_is_extracted(name, content, kind, subtype):
    result = _review(_mail(name, content, kind, subtype))
    assert result.status == "extracted" and result.extracted is not None and result.extracted.blocks


def test_an_attachment_zip_that_is_not_a_health_export_is_unsupported_and_nothing_is_extracted():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", b"hello")
    result = _review(_mail("bundle.zip", buffer.getvalue(), "application", "zip"))
    assert result.status == "unsupported_format" and result.extracted is None


def test_a_declared_type_that_does_not_match_the_extension_is_refused():
    with pytest.raises(AttachmentRefused) as refused:
        _review(_mail("march.qif", QIF, "image", "png"))
    assert "attachment" in str(refused.value)
