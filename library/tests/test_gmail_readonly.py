from __future__ import annotations

import base64
from urllib.parse import parse_qs, urlparse

import pytest

from library import batch, gmail


def test_gmail_oauth_requests_only_readonly_scope():
    url = gmail.authorization_url("client", "http://127.0.0.1/callback", "state", "challenge")
    query = parse_qs(urlparse(url).query)
    assert query["scope"] == [gmail.READONLY_SCOPE]
    assert query["code_challenge_method"] == ["S256"]
    assert query["access_type"] == ["offline"]



def test_oauth_request_uses_fresh_state_and_s256_pkce():
    first = gmail.create_oauth_request("client", "http://127.0.0.1/callback")
    second = gmail.create_oauth_request("client", "http://127.0.0.1/callback")
    assert first[1] != second[1]
    assert first[2] != second[2]
    query = parse_qs(urlparse(first[0]).query)
    assert query["state"] == [first[1]]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == [gmail.READONLY_SCOPE]

def test_gmail_client_fails_closed_without_safety_gate():
    with pytest.raises(gmail.SafetyGateRequired):
        gmail.GmailReadOnlyClient("access-token", None)


def test_gmail_message_must_pass_safety_gate_before_return(monkeypatch):
    checked = []

    def gate(kind, content, metadata):
        checked.append((kind, content, metadata))
        return False

    client = gmail.GmailReadOnlyClient("access-token", gate)
    encoded = base64.urlsafe_b64encode(b"private message").decode().rstrip("=")
    monkeypatch.setattr(
        client,
        "_get",
        lambda path, query=None: {
            "id": "m1",
            "threadId": "t1",
            "payload": {
                "headers": [{"name": "Subject", "value": "Test"}],
                "mimeType": "text/plain",
                "body": {"data": encoded},
            },
        },
    )
    with pytest.raises(gmail.UnsafeContent):
        client.get_safe_message("m1")
    assert len(checked) == 1 and checked[0][0] == "email"
    assert b"private message" in checked[0][1]


def test_each_gmail_attachment_is_checked_independently(monkeypatch):
    checked = []

    def gate(kind, content, metadata):
        checked.append((kind, content, metadata))
        return kind == "attachment"

    client = gmail.GmailReadOnlyClient("access-token", gate)
    payload = base64.urlsafe_b64encode(b"safe attachment bytes").decode().rstrip("=")
    monkeypatch.setattr(client, "_get", lambda path, query=None: {"data": payload})
    attachment = client.get_safe_attachment("m1", "a1", "receipt.pdf", "application/pdf")
    assert attachment.data == b"safe attachment bytes"
    assert checked == [
        (
            "attachment",
            b"safe attachment bytes",
            {
                "message_id": "m1",
                "filename": "receipt.pdf",
                "mime_type": "application/pdf",
            },
        )
    ]




def test_unsafe_remote_attachment_blocks_the_entire_message(monkeypatch):
    def gate(kind, content, metadata):
        return kind == "email"

    client = gmail.GmailReadOnlyClient("access-token", gate)
    payload = base64.urlsafe_b64encode(b"dangerous bytes").decode().rstrip("=")

    def get(path, query=None):
        if path == "messages/m1":
            return {
                "id": "m1",
                "threadId": "t1",
                "payload": {
                    "headers": [{"name": "Subject", "value": "Test"}],
                    "mimeType": "multipart/mixed",
                    "parts": [
                        {
                            "filename": "payload.bin",
                            "mimeType": "application/octet-stream",
                            "body": {"attachmentId": "a1"},
                        }
                    ],
                },
            }
        return {"data": payload}

    monkeypatch.setattr(client, "_get", get)
    with pytest.raises(gmail.UnsafeContent):
        client.get_safe_message("m1")


def test_message_is_not_released_until_inline_attachment_is_checked(monkeypatch):
    checked = []

    def gate(kind, content, metadata):
        checked.append(kind)
        return True

    client = gmail.GmailReadOnlyClient("access-token", gate)
    body = base64.urlsafe_b64encode(b"message body").decode().rstrip("=")
    attachment = base64.urlsafe_b64encode(b"attachment bytes").decode().rstrip("=")
    monkeypatch.setattr(
        client,
        "_get",
        lambda path, query=None: {
            "id": "m1",
            "threadId": "t1",
            "payload": {
                "headers": [{"name": "Subject", "value": "Test"}],
                "mimeType": "multipart/mixed",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": body}},
                    {
                        "filename": "invoice.txt",
                        "mimeType": "text/plain",
                        "body": {"data": attachment},
                    },
                ],
            },
        },
    )
    message = client.get_safe_message("m1")
    assert checked == ["attachment", "email"]
    assert message.text_parts == ("message body",)
    assert len(message.attachments) == 1
    assert message.attachments[0].data == b"attachment bytes"


def test_gmail_history_returns_deduplicated_ids_and_cursor_without_message_content(monkeypatch):
    client = gmail.GmailReadOnlyClient("access-token", lambda *_: True)
    monkeypatch.setattr(
        client,
        "_get",
        lambda path, query=None: {
            "history": [
                {"messagesAdded": [{"message": {"id": "m1"}}, {"message": {"id": "m2"}}]},
                {"messagesAdded": [{"message": {"id": "m1"}}]},
            ],
            "nextPageToken": "next",
            "historyId": "900",
        },
    )
    ids, next_page, cursor = client.list_history("800")
    assert ids == ["m1", "m2"]
    assert next_page == "next"
    assert cursor == "900"


def test_local_batch_never_persists_mail_or_mbox(tmp_path):
    inbox = tmp_path / "in"
    out = tmp_path / "out"
    inbox.mkdir()
    (inbox / "message.eml").write_text(
        "From: sender@example.com\nTo: owner@example.com\nSubject: private\n\nsecret body"
    )
    (inbox / "mailbox.mbox").write_text(
        "From sender@example.com Thu Jan  1 00:00:00 2026\n"
        "From: sender@example.com\nSubject: private\n\nsecret body\n"
    )
    counts = batch.process_inbox(inbox, out, isolated=False)
    assert counts["parsed"] == 0
    assert counts["skipped"] == 2
    assert not list(out.glob("*.json"))


def test_detected_email_without_mail_extension_is_rejected(tmp_path):
    inbox = tmp_path / "in"
    out = tmp_path / "out"
    inbox.mkdir()
    (inbox / "message.txt").write_text(
        "From: sender@example.com\nTo: owner@example.com\n"
        "Subject: private\nDate: Thu, 1 Jan 2026 00:00:00 +0000\n\nsecret body"
    )
    counts = batch.process_inbox(inbox, out, isolated=False)
    assert counts["parsed"] == 0
    assert counts["skipped"] == 1
    assert not list(out.glob("*.json"))
