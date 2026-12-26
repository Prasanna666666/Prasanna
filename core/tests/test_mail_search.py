"""Mail search, sort, filter and attachment text on SYNTHETIC messages only (no real mail). The encrypted index uses a test
key; the owner's Keychain key is not used here."""

from __future__ import annotations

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
    return {"id": mid, "sender": sender, "date": date, "subject": subject, "body": body, "raw": msg.as_bytes()}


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
    assert ("invoice.pdf", "unreadable") in reasons or ("invoice.pdf", "pdf_parser_not_installed") in reasons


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
