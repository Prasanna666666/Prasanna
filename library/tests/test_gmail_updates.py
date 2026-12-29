from __future__ import annotations

from pathlib import Path

from library import gmail_updates
from library.gmail import SafeGmailMessage


def test_refresh_exposes_only_recent_safe_headers_and_persists_cursor_only(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    monkeypatch.setenv("ATLAS_GMAIL_CLIENT_ID", "client-id")
    message = SafeGmailMessage(
        "message-1",
        "thread-1",
        "120",
        "1767000000000",
        {"subject": "Invoice", "from": "sender@example.com", "date": "Mon, 29 Dec 2026 10:00:00 +0000"},
        ("private message body must not be cached",),
        (),
    )

    class FakeClient:
        pass

    def fake_sync(client, checkpoint, consume):
        assert checkpoint == tmp_path / "gmail-history.json"
        consume(message)

        class Result:
            initialized = False
            messages_processed = 1
            recovered_expired_history = False

        return Result()

    monkeypatch.setattr(gmail_updates, "client_from_keychain", lambda client_id: FakeClient())
    monkeypatch.setattr(gmail_updates, "sync_gmail", fake_sync)
    gmail_updates._recent.clear()

    result = gmail_updates.refresh_gmail_updates()

    assert result["connected"] is True
    assert result["new_messages"] == 1
    assert result["messages"][0]["subject"] == "Invoice"
    assert result["messages"][0]["from"] == "sender@example.com"
    assert "private message body" not in str(result)
    assert not (tmp_path / "gmail-history.json").exists()


def test_refresh_reports_unconfigured_without_attempting_connection(monkeypatch):
    monkeypatch.delenv("ATLAS_GMAIL_CLIENT_ID", raising=False)
    result = gmail_updates.refresh_gmail_updates()
    assert result == {
        "connected": False,
        "messages": [],
        "new_messages": 0,
        "recovered_expired_history": False,
        "error": None,
    }


def test_refresh_failure_does_not_expose_provider_or_message_details(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    monkeypatch.setenv("ATLAS_GMAIL_CLIENT_ID", "client-id")
    monkeypatch.setattr(gmail_updates, "client_from_keychain", lambda client_id: (_ for _ in ()).throw(RuntimeError("secret token")))
    result = gmail_updates.refresh_gmail_updates()
    assert result["error"] == "Gmail could not be refreshed; check the connection and message safety checks."
    assert "secret token" not in str(result)
