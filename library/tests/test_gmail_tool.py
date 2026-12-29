from __future__ import annotations

import pytest

from library import gmail, gmail_updates, tools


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

    def fake_search(query, limit):
        assert query == "subject:invoice"
        assert limit == 5
        return {
            "count": 1,
            "messages": [
                {
                    "headers": {"From": "sender@example.com", "Subject": "Invoice"},
                    "attachments": ["invoice.pdf"],
                    "text": "Please see invoice attached.",
                }
            ],
            "source": "Gmail live retrieval; no mailbox content is stored",
        }

    monkeypatch.setattr(gmail_updates, "search_gmail_messages", fake_search)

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
