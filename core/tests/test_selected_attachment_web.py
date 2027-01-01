"""MAIL-03 / PRD-O04: the website's page for one attachment of one picked message, over the signed selected-message routes. Synthetic only."""

import re
import sys
from email.message import EmailMessage
from pathlib import Path

import pytest
from conftest import KEY, World
from synthetic_files import docx, pdf
from test_api import Harness
from test_mail_selected_review import MESSAGE, FixtureAccess, FixtureMailbox

from atlas_core.attachment_review import MailAttachmentAuthority, SelectedMailReviewPort
from atlas_core.mail import MailIndex, source_id_for

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "tools"), str(Path(__file__).resolve().parents[1] / "client")]

import atlas_attachment_web as page  # noqa: E402
import atlas_chat_web  # noqa: E402
import atlas_core_link  # noqa: E402
from atlas_client import ClientError  # noqa: E402

from atlas_core.mail_safety import require_clean  # noqa: E402

DOCX = "vnd.openxmlformats-officedocument.wordprocessingml.document"
FILES = [
    ("receipt.txt", "text", "plain", b"Maple Lantern receipt.\nInvoice total 470.50 EUR.\n"),
    ("rows.csv", "text", "csv", b"item,amount\nlamp,14.27\n"),
    ("letter.docx", "application", DOCX, docx(["Dear owner.", "The renewal fee is 88.10 EUR."])),
    ("bill.pdf", "application", "pdf", pdf([["Synthetic first page."], ["Water charge 31.25 EUR."]])),
    ("tool.exe", "application", "octet-stream", b"MZ synthetic"),
    ("broken.docx", "application", DOCX, b"not a zip file"),
]


class SignedClient:
    """The website's AtlasClient, answered by the real CoreApi through signed requests."""

    def __init__(self, owner):
        self.owner, self.paths = owner, []

    def _send(self, method, path, body):
        self.paths.append(path)
        status, value = self.owner.json(method, path, body, version="1.1")
        if status != 200:
            raise ClientError(value["code"], "refused")
        return value

    def get(self, path):
        return self._send("GET", path, None)

    def post_json(self, path, body):
        return self._send("POST", path, body)


@pytest.fixture
def site(tmp_path, monkeypatch):
    # These tests are about the review's own refusals behind the mail check; the check would hold this whole message for its program file (tested below).
    monkeypatch.setattr("atlas_core.mail.require_clean", lambda raw: raw)
    email = EmailMessage()
    email.set_content(MESSAGE["body"])
    for name, kind, subtype, data in FILES:
        email.add_attachment(data, maintype=kind, subtype=subtype, filename=name)
    mailbox = FixtureMailbox()
    mailbox.raw = email.as_bytes()
    access = FixtureAccess()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=access)
    world = World(tmp_path, [])
    owner = Harness(world)
    authority = MailAttachmentAuthority("mail", "mail_attachment", lambda: "body-generation")
    owner.api._selected_attachments = SelectedMailReviewPort(index, "mail", "mail_attachment", authority.grant_id, authority.retain)
    owner.api._mail_attachment_access = authority.status
    client = SignedClient(owner)
    index.scan()
    index.run()
    source_id = source_id_for(MESSAGE["message_id"])
    message = {"message": source_id, "version": index.get(source_id).version_sha256}
    yield atlas_core_link.CoreLink(client).attachment, message, mailbox, client
    index.close()
    world.store.close()


def hidden(html, name):
    return re.search(f"name='{name}' value='([^']*)'", html).group(1)


def open_attachment(call, message, part):
    listed = page.selected_post(call, message | {"action": "list"}).decode()
    fields = message | {"ticket": hidden(listed, "ticket"), "part": str(part)}
    return fields, page.selected_post(call, fields | {"action": "preview"}).decode()


def test_a_message_with_a_program_attached_is_not_opened_for_review(site, monkeypatch):
    call, message, _mailbox, _client = site
    monkeypatch.setattr("atlas_core.mail.require_clean", require_clean)
    page.selected_post(call, message | {"action": "allow"})
    listed = page.selected_post(call, message | {"action": "list"}).decode()
    assert "tool.exe" not in listed and "receipt.txt" not in listed


def test_nothing_is_read_until_the_owner_allows_review_and_lists_the_picked_message(site):
    call, message, mailbox, client = site
    first = page.selected_page(call, {key: [value] for key, value in message.items()}).decode()
    assert "Allow attachment review" in first and mailbox.attachment_snapshots == 0
    refused = page.selected_post(call, message | {"action": "list"}).decode()
    assert "may not read this attachment" in refused and mailbox.attachment_snapshots == 0
    allowed = page.selected_post(call, message | {"action": "allow"}).decode()
    assert "List this message" in allowed and mailbox.attachment_snapshots == 0
    listed = page.selected_post(call, message | {"action": "list"}).decode()
    assert all(name in listed for name, *_ in FILES) and "MIME part 1" in listed
    assert "470.50" not in listed and "88.10" not in listed and mailbox.attachment_snapshots == 1
    assert not any("mailbox-search" in path for path in client.paths)


@pytest.mark.parametrize(
    ("part", "words", "locator", "passage"),
    [
        (1, "total", "line 2", "Invoice total 470.50 EUR."),
        (2, "lamp", "line 2", "lamp,14.27"),
        (3, "renewal fee", "line 3", "The renewal fee is 88.10 EUR."),
        (4, "water charge", "page 2, line 3", "Water charge 31.25 EUR."),
    ],
)
def test_txt_csv_docx_and_pdf_show_the_exact_passage_and_locator(site, part, words, locator, passage):
    call, message, mailbox, _ = site
    page.selected_post(call, message | {"action": "allow"})
    fields, shown = open_attachment(call, message, part)
    assert "Read in full." in shown and passage in shown
    before = mailbox.attachment_snapshots
    found = page.selected_post(call, fields | {"action": "find", "query": words}).decode()
    assert f"{locator}</small>" in found and passage in found and f"<q>{words}</q>" in found
    assert mailbox.attachment_snapshots == before + 1  # only the picked attachment's message was read, once
    missing = page.selected_post(call, fields | {"action": "find", "query": "absentword"}).decode()
    assert "not found in the text that was read" in missing


def test_an_unsupported_or_damaged_attachment_is_reported_with_a_reason_and_no_text(site):
    call, message, _, _ = site
    page.selected_post(call, message | {"action": "allow"})
    fields, shown = open_attachment(call, message, 5)
    assert "Unsupported: Atlas cannot read this file type" in shown and "synthetic" not in shown
    found = page.selected_post(call, fields | {"action": "find", "query": "synthetic"}).decode()
    assert "Unsupported or unreadable" in found and "Exact passages" not in found
    _, damaged = open_attachment(call, message, 6)
    assert "Unsupported or unreadable" in damaged and "not a zip" not in damaged


def test_a_closed_review_and_a_forged_form_read_nothing(site):
    call, message, mailbox, client = site
    page.selected_post(call, message | {"action": "allow"})
    fields, _ = open_attachment(call, message, 1)
    assert "The review is closed." in page.selected_post(call, fields | {"action": "close"}).decode()
    before = mailbox.attachment_snapshots
    assert "closed or expired" in page.selected_post(call, fields | {"action": "preview"}).decode()
    calls = len(client.paths)
    assert "not valid" in page.selected_post(call, {"message": "../x", "version": "y", "action": "list"}).decode()
    assert len(client.paths) == calls and mailbox.attachment_snapshots == before
    assert call("/v1/mail/attachments/mailbox-search/begin", {}) == {"code": "connection"}
    assert "Ask a question" in page.selected_page(call, {}).decode() and len(client.paths) == calls


def test_a_cited_mail_message_links_to_its_attachments():
    evidence = {"source_type": "mail", "source_id": "m" + "a" * 24, "version_sha256": "b" * 64}
    link = atlas_chat_web._review_link({"evidence": evidence, "quote": "Synthetic"})
    assert f"/mail/attachments?message={evidence['source_id']}&amp;version={'b' * 64}" in link
    assert atlas_chat_web._review_link({"evidence": evidence | {"source_id": "gmail-1"}, "quote": "Synthetic"}) == ""
