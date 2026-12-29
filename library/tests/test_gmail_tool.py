from __future__ import annotations

from types import SimpleNamespace

import pytest

from library import gmail, tools


def test_gmail_tool_retrieves_transiently_and_returns_only_checked_fields(monkeypatch):
    message = gmail.SafeGmailMessage(
        message_id="m1",
        thread_id="t1",
        history_id="10",
        internal_date="1700000000000",
        headers={"From": "sender@example.com", "Subject": "Invoice", "X-Private": "omit"},
        text_parts=("Please see invoice attached.",),
        attachments=(gmail.GmailAttachment("m1", "a1", "invoice.pdf", "application/pdf", b"%PDF-checked"),),
    )

    class FakeClient:
        def search_messages(self, query, max_messages):
            assert query == "subject:invoice"
            assert max_messages == 5
            return [message]

    monkeypatch.setenv("ATLAS_GMAIL_CLIENT_ID", "test-client")
    monkeypatch.setattr(gmail, "client_from_keychain", lambda client_id: FakeClient())

    result, items = tools.search_gmail(None, None, {"query": "subject:invoice"})

    assert items == []
    assert result["count"] == 1
    assert result["messages"][0]["headers"] == {"From": "sender@example.com", "Subject": "Invoice"}
    assert result["messages"][0]["attachments"] == ["invoice.pdf"]
    assert result["messages"][0]["text"] == "Please see invoice attached."
    assert "no mailbox content is stored" in result["source"]


def test_gmail_tool_requires_connection(monkeypatch):
    monkeypatch.delenv("ATLAS_GMAIL_CLIENT_ID", raising=False)
    with pytest.raises(ValueError, match="not connected"):
        tools.search_gmail(None, None, {"query": "invoice"})
