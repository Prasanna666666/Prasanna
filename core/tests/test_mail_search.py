"""Mail search, sort, filter and attachment text on SYNTHETIC messages only (no real mail). The encrypted index uses a test
key; the owner's Keychain key is not used here."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import zipfile
from email.message import EmailMessage

import pytest

from atlas_core import mail_search as ms

KEY = os.urandom(32)
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def docx_bytes(*paragraphs: str) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        f"{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buf.getvalue()


def message(mid, sender, date, subject, body, attachments=()):
    msg = EmailMessage()
    msg["From"], msg["Subject"], msg["Date"] = sender, subject, date
    msg.set_content(body)
    for name, maintype_subtype, data in attachments:
        maintype, subtype = maintype_subtype.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    raw = msg.as_bytes()
    # the mail row's content_sha: the version the attachment index entry is stored under (synthetic: a digest of the raw bytes)
    return {"id": mid, "sender": sender, "date": date, "subject": subject, "body": body, "raw": raw, "content_sha": hashlib.sha256(raw).hexdigest()}


@pytest.fixture
def mailbox():
    return [
        message(
            "m1",
            "alice@example.invalid",
            "2026-03-01T09:00:00Z",
            "Quarterly plan",
            "Let us meet about the budget.",
            [
                ("plan.txt", "text/plain", b"Budget line: travel allowance 4200\nNotes on hiring"),
                ("brief.docx", DOCX, docx_bytes("Contract renewal date is 14 June")),
            ],
        ),
        message(
            "m2", "bob@example.invalid", "2026-04-10T12:00:00Z", "Holiday photos", "Here are the photos.", [("beach.png", "image/png", b"\x89PNG synthetic")]
        ),
        message(
            "m3", "alice@example.invalid", "2026-05-02T08:30:00Z", "Invoice", "Invoice attached.", [("invoice.pdf", "application/pdf", b"%PDF-1.4 broken")]
        ),
    ]


def test_query_words_phrases_and_exclusions():
    q = ms.parse_query('budget "travel allowance" -draft')
    assert q.words == ("budget", "travel allowance") and q.excluded == ("draft",)
    with pytest.raises(ms.MailSearchError) as refused:
        ms.parse_query("   ")
    assert refused.value.code == "empty_query"
    with pytest.raises(ms.MailSearchError) as only:
        ms.parse_query("-draft")
    assert only.value.code == "only_exclusions"
    with pytest.raises(ms.MailSearchError) as long:
        ms.parse_query("x" * (ms.MAX_QUERY_CHARS + 1))
    assert long.value.code == "query_too_long"


def test_body_search_matches_whole_words_only(mailbox):
    assert [h["id"] for h in ms.run(mailbox, "budget")["hits"]] == ["m1"]
    assert ms.run(mailbox, "bud")["hits"] == []


def test_search_inside_text_and_word_attachments(tmp_path, mailbox):
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    out = ms.run(mailbox, "allowance", index)
    assert [h["id"] for h in out["hits"]] == ["m1"]
    assert out["hits"][0]["matched_in"] == ["attachment"]
    assert out["hits"][0]["attachment_hits"][0]["attachment"] == "plan.txt"
    out = ms.run(mailbox, "renewal 14", index)
    assert out["hits"][0]["attachment_hits"][0]["attachment"] == "brief.docx"


def test_csv_and_pdf_attachments_are_searched_in_the_index(tmp_path):
    """MAIL-03: CSV and a valid PDF are searched inside, like text and Word; the PDF part needs the optional PDF reader (skipped without it)."""
    pytest.importorskip("pypdf")
    from synthetic_files import pdf

    rows = message(
        "m4",
        "carol@example.invalid",
        "2026-06-01T10:00:00Z",
        "Utilities",
        "Bills attached.",
        [
            ("usage.csv", "text/csv", b"month,units\nJanuary,310\nFebruary,295\n"),
            ("bill.pdf", "application/pdf", pdf([["Synthetic first page."], ["Water charge 31.25 EUR."]])),
        ],
    )
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    out = ms.run([rows], "February 295", index)
    assert out["hits"][0]["attachment_hits"] == [{"attachment": "usage.csv", "line": "February,295"}]
    out = ms.run([rows], "water 31.25", index)
    assert [h["attachment"] for h in out["hits"][0]["attachment_hits"]] == ["bill.pdf"]
    assert "Water charge 31.25 EUR." in out["hits"][0]["attachment_hits"][0]["line"]


def test_unsupported_and_unreadable_attachments_are_reported_not_skipped(tmp_path, mailbox):
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    out = ms.run(mailbox, "photos", index)
    assert ("beach.png", "format_not_supported") in {(n["attachment"], n["reason"]) for n in out["not_searched"]}
    out = ms.run(mailbox, "invoice", index)
    reasons = {(n["attachment"], n["reason"]) for n in out["not_searched"]}
    assert ("invoice.pdf", "corrupt") in reasons  # the shared registry's code for a PDF that cannot be parsed (ATTACHMENT_FORMAT_SPEC section 2)


def test_the_index_is_encrypted_owner_only_and_needs_its_key(tmp_path, mailbox):
    root = tmp_path / "idx"
    ms.run(mailbox, "allowance", ms.AttachmentIndex(root, KEY))
    files = list(root.glob("*.idx"))
    assert files and all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in files)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    for p in files:
        assert b"allowance" not in p.read_bytes()
    rebuilt = ms.run(mailbox, "allowance", ms.AttachmentIndex(root, os.urandom(32)))
    assert [h["id"] for h in rebuilt["hits"]] == ["m1"]  # the message is re-read, never trusted from a file another key wrote


def test_a_changed_message_is_read_again(tmp_path, mailbox):
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    assert ms.run(mailbox, "allowance", index)["hits"]
    mailbox[0] = message(
        "m1",
        "alice@example.invalid",
        "2026-03-01T09:00:00Z",
        "Quarterly plan",
        "Let us meet about the budget.",
        [("plan.txt", "text/plain", b"Budget line: now 5000")],
    )
    assert ms.run(mailbox, "allowance", index)["hits"] == []
    assert [h["id"] for h in ms.run(mailbox, "5000", index)["hits"]] == ["m1"]


def test_forget_and_clear_remove_index_files(tmp_path, mailbox):
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    ms.run(mailbox, "allowance", index)
    assert index.forget("m1") is True and index.forget("m1") is False
    ms.run(mailbox, "allowance", index)
    assert index.clear() >= 1
    assert list((tmp_path / "idx").glob("*.idx")) == []


def test_sort_and_filter(mailbox):
    assert [h["id"] for h in ms.run(mailbox, "example", sort="date", descending=False)["hits"]] == ["m1", "m2", "m3"]
    assert [h["id"] for h in ms.run(mailbox, "example", sort="sender")["hits"]] == ["m2", "m1", "m3"]
    assert [h["id"] for h in ms.run(mailbox, "example", filters=ms.Filters(sender="ALICE"))["hits"]] == ["m3", "m1"]
    assert [h["id"] for h in ms.run(mailbox, "example", filters=ms.Filters(since="2026-04-01", until="2026-04-30"))["hits"]] == ["m2"]
    with pytest.raises(ms.MailSearchError):
        ms.run(mailbox, "example", sort="size")


def test_an_attachment_cut_at_the_line_cap_is_reported_as_first_lines_only(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "MAX_LINES_PER_ATTACHMENT", 3)
    body = "\n".join(f"line {n}" for n in range(1, 6)) + "\nneedle beyond the cap"
    box = [message("big", "alice@example.invalid", "2026-06-01T09:00:00Z", "Long", "short body", [("long.txt", "text/plain", body.encode())])]
    out = ms.run(box, "needle", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert out["hits"] == []  # the cut part is not searched
    assert {"message": "big", "attachment": "long.txt", "reason": "first_lines_only"} in out["not_searched"]


def test_a_message_without_an_id_is_refused_with_a_code_not_a_key_error(mailbox):
    broken = [dict(m) for m in mailbox]
    del broken[0]["id"]
    with pytest.raises(ms.MailSearchError) as refused:
        ms.run(broken, "boiler")
    assert refused.value.args == ("bad_message",)


# ---- MAIL-03: the mailbox index reads attachments through the shared registry (ATTACHMENT_FORMAT_SPEC section 2) ----------------------------


def _reasons(out, message_id):
    return {(n["attachment"], n["reason"]) for n in out["not_searched"] if n["message"] == message_id}


def _scanned_pdf(text_pages=()) -> bytes:
    """A PDF whose last page is only painted vector marks (no text): a scanned page needing OCR. Text pages, if given, come first."""
    import pypdf
    from pypdf.generic import DecodedStreamObject, NameObject
    from synthetic_files import pdf

    out = pypdf.PdfWriter()
    if text_pages:
        for page in pypdf.PdfReader(io.BytesIO(pdf([list(p) for p in text_pages]))).pages:
            out.add_page(page)
    blank = out.add_blank_page(width=612, height=792)
    stream = DecodedStreamObject()
    stream.set_data(b"10 10 100 100 re f")
    blank[NameObject("/Contents")] = out._add_object(stream)
    target = io.BytesIO()
    out.write(target)
    return target.getvalue()


def test_the_index_refuses_an_encrypted_pdf_and_shows_none_of_it(tmp_path):
    pytest.importorskip("pypdf")
    from synthetic_files import encrypted_pdf

    box = [
        message(
            "enc",
            "alice@example.invalid",
            "2026-06-01T10:00:00Z",
            "Locked",
            "body",
            [("locked.pdf", "application/pdf", encrypted_pdf([["Secret Lockedword"]]))],
        )
    ]
    out = ms.run(box, "lockedword", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert out["hits"] == [] and ("locked.pdf", "encrypted") in _reasons(out, "enc")


def test_a_scanned_pdf_with_no_text_is_reported_as_needing_ocr_and_never_guessed(tmp_path):
    pytest.importorskip("pypdf")
    box = [message("scan", "alice@example.invalid", "2026-06-01T10:00:00Z", "Scanned", "body", [("scan.pdf", "application/pdf", _scanned_pdf())])]
    out = ms.run(box, "scan", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert out["hits"] == [] and ("scan.pdf", "ocr_required") in _reasons(out, "scan")


def test_a_pdf_with_one_scanned_page_is_searched_on_its_text_and_names_the_page_that_was_not_read(tmp_path):
    pytest.importorskip("pypdf")
    box = [
        message(
            "mixed",
            "alice@example.invalid",
            "2026-06-01T10:00:00Z",
            "Mixed",
            "body",
            [("mixed.pdf", "application/pdf", _scanned_pdf([["Payment details with Mixedword."]]))],
        )
    ]
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    out = ms.run(box, "mixedword", index)
    assert [h["attachment_hits"][0]["attachment"] for h in out["hits"]] == ["mixed.pdf"]
    assert ("mixed.pdf", "ocr_required") in _reasons(out, "mixed")  # partial: the scanned page is named, not guessed


def test_a_pdf_that_takes_too_long_is_reported_as_timeout_on_the_mailbox_path(tmp_path, monkeypatch):
    pytest.importorskip("pypdf")
    import itertools

    from synthetic_files import pdf

    from atlas_core import document_formats
    from atlas_core.document_formats import EXTRACT_SECONDS, EXTRACTORS, PdfExtractor

    ticks = itertools.chain([0.0, 1.0], itertools.repeat(EXTRACT_SECONDS + 1.0))
    monkeypatch.setitem(EXTRACTORS, ".pdf", PdfExtractor(clock=lambda: next(ticks)))
    box = [message("slow", "alice@example.invalid", "2026-06-01T10:00:00Z", "Slow", "body", [("slow.pdf", "application/pdf", pdf([["one"], ["two"]]))])]
    out = ms.run(box, "one", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert out["hits"] == [] and ("slow.pdf", "timeout") in _reasons(out, "slow")
    assert document_formats.MAX_PAGES > 1  # the cap is not what refused it


def test_a_pdf_over_the_page_cap_is_reported_as_oversized(tmp_path, monkeypatch):
    pytest.importorskip("pypdf")
    from synthetic_files import pdf

    from atlas_core import document_formats

    monkeypatch.setattr(document_formats, "MAX_PAGES", 1)
    box = [message("long", "alice@example.invalid", "2026-06-01T10:00:00Z", "Long", "body", [("long.pdf", "application/pdf", pdf([["a"], ["b"]]))])]
    out = ms.run(box, "a", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert out["hits"] == [] and ("long.pdf", "oversized") in _reasons(out, "long")


def test_a_word_file_declaring_a_dtd_or_an_entity_is_refused_as_corrupt(tmp_path):
    from synthetic_files import docx

    dtd = (
        b'<?xml version="1.0"?><!DOCTYPE w:document [<!ENTITY a "Dtdword">]>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>&a;</w:t></w:r></w:p></w:body></w:document>'
    )
    box = [
        message("dtd", "alice@example.invalid", "2026-06-01T10:00:00Z", "Dtd", "body", [("dtd.docx", DOCX, docx(document_xml=dtd))]),
        message("plain", "alice@example.invalid", "2026-06-02T10:00:00Z", "Plain", "body", [("plain.docx", DOCX, docx(["Plainword here."]))]),
    ]
    out = ms.run(box, "dtdword", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert out["hits"] == [] and ("dtd.docx", "corrupt") in _reasons(out, "dtd")
    assert [h["id"] for h in ms.run(box, "plainword", ms.AttachmentIndex(tmp_path / "idx2", KEY))["hits"]] == ["plain"]


def test_bank_downloads_and_calendar_files_are_searched_and_other_formats_are_named(tmp_path):
    box = [
        message(
            "docs",
            "alice@example.invalid",
            "2026-06-01T10:00:00Z",
            "Files",
            "body",
            [
                ("march.qif", "application/qif", b"!Type:Bank\nD10/03/26\nT-4.50\nP Qifword\n^\n"),
                ("reminders.ics", "text/calendar", b"BEGIN:VTODO\nSUMMARY:Icsword renewal\nEND:VTODO\n"),
                ("other.xml", "application/xml", b"<notes><n>Xmlword</n></notes>"),
                ("archive.7z", "application/x-7z-compressed", b"7z\xbc\xaf\x27\x1c"),
            ],
        )
    ]
    index = ms.AttachmentIndex(tmp_path / "idx", KEY)
    assert {h["attachment"] for h in ms.run(box, "qifword", index)["hits"][0]["attachment_hits"]} == {"march.qif"}
    assert [h["attachment"] for h in ms.run(box, "icsword", index)["hits"][0]["attachment_hits"]] == ["reminders.ics"]
    out = ms.run(box, "xmlword", index)
    assert out["hits"] == [] and {("other.xml", "format_not_supported"), ("archive.7z", "format_not_supported")} <= _reasons(out, "docs")


def test_a_generic_type_is_read_by_its_extension_only_when_the_format_is_supported(tmp_path):
    box = [
        message(
            "octet",
            "alice@example.invalid",
            "2026-06-01T10:00:00Z",
            "Octet",
            "body",
            [("memo.docx", "application/octet-stream", docx_bytes("Octetword memo."))],
        )
    ]
    out = ms.run(box, "octetword", ms.AttachmentIndex(tmp_path / "idx", KEY))
    assert [h["attachment_hits"][0]["attachment"] for h in out["hits"]] == ["memo.docx"]
