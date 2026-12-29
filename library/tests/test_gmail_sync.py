from __future__ import annotations

from pathlib import Path

import pytest

from library.gmail import GmailHistoryExpired, SafeGmailMessage, UnsafeContent
from library.gmail_checkpoint import load_checkpoint, save_checkpoint
from library.gmail_sync import sync_gmail


class FakeGmail:
    def __init__(self):
        self.history_calls = []
        self.messages = {}
        self.pages = []
        self.message_pages = []
        self.message_calls = []

    def get_profile_history_id(self):
        return "100"

    def list_history(self, start_history_id, page_token=None):
        self.history_calls.append((start_history_id, page_token))
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page

    def list_message_ids(self, query, page_token=None, max_results=100):
        self.message_calls.append((query, page_token, max_results))
        return self.message_pages.pop(0)

    def get_safe_message(self, message_id):
        value = self.messages[message_id]
        if isinstance(value, Exception):
            raise value
        return value


def message(message_id):
    return SafeGmailMessage(message_id, "thread", "105", "0", {}, ("transient",), ())


def test_first_sync_sets_baseline_without_importing_old_mail(tmp_path: Path):
    client = FakeGmail()
    result = sync_gmail(client, tmp_path / "gmail-cursor.json", lambda _: pytest.fail("must not consume"))
    assert result.initialized
    assert result.messages_processed == 0
    assert load_checkpoint(tmp_path / "gmail-cursor.json").history_id == "100"


def test_sync_processes_all_pages_before_advancing_cursor(tmp_path: Path):
    path = tmp_path / "gmail-cursor.json"
    save_checkpoint(path, "100")
    client = FakeGmail()
    client.pages = [(["m1", "m2"], "page-2", "103"), (["m3"], "", "105")]
    client.messages = {key: message(key) for key in ("m1", "m2", "m3")}
    consumed = []
    result = sync_gmail(client, path, consumed.append)
    assert [item.message_id for item in consumed] == ["m1", "m2", "m3"]
    assert result.messages_processed == 3
    assert result.history_id == "105"
    assert client.history_calls == [("100", None), ("100", "page-2")]
    assert load_checkpoint(path).history_id == "105"


def test_failed_safety_or_consumer_leaves_cursor_unchanged(tmp_path: Path):
    path = tmp_path / "gmail-cursor.json"
    save_checkpoint(path, "100")
    client = FakeGmail()
    client.pages = [(["m1", "m2"], "", "105")]
    client.messages = {"m1": message("m1"), "m2": UnsafeContent("attachment rejected")}
    consumed = []
    with pytest.raises(UnsafeContent):
        sync_gmail(client, path, consumed.append)
    assert [item.message_id for item in consumed] == ["m1"]
    assert load_checkpoint(path).history_id == "100"


def test_page_limit_does_not_advance_cursor(tmp_path: Path):
    path = tmp_path / "gmail-cursor.json"
    save_checkpoint(path, "100")
    client = FakeGmail()
    client.pages = [([], "next", "103")]
    with pytest.raises(RuntimeError, match="page limit"):
        sync_gmail(client, path, lambda _: None, max_pages=1)
    assert load_checkpoint(path).history_id == "100"


def test_expired_history_uses_bounded_recent_catch_up_and_advances_cursor(tmp_path: Path):
    path = tmp_path / "gmail-cursor.json"
    save_checkpoint(path, "50")
    client = FakeGmail()
    client.pages = [GmailHistoryExpired("expired")]
    client.message_pages = [(["m1", "m2"], "page-2"), (["m3"], "")]
    client.messages = {key: message(key) for key in ("m1", "m2", "m3")}
    consumed = []
    result = sync_gmail(client, path, consumed.append)
    assert result.recovered_expired_history
    assert result.messages_processed == 3
    assert result.history_id == "100"
    assert [item.message_id for item in consumed] == ["m1", "m2", "m3"]
    assert client.message_calls == [
        ("newer_than:30d", None, 100),
        ("newer_than:30d", "page-2", 100),
    ]
    assert load_checkpoint(path).history_id == "100"


def test_expired_history_safety_failure_keeps_old_cursor(tmp_path: Path):
    path = tmp_path / "gmail-cursor.json"
    save_checkpoint(path, "50")
    client = FakeGmail()
    client.pages = [GmailHistoryExpired("expired")]
    client.message_pages = [(["m1"], "")]
    client.messages = {"m1": UnsafeContent("attachment rejected")}
    with pytest.raises(UnsafeContent):
        sync_gmail(client, path, lambda _: None)
    assert load_checkpoint(path).history_id == "50"


def test_expired_history_page_limit_keeps_old_cursor(tmp_path: Path):
    path = tmp_path / "gmail-cursor.json"
    save_checkpoint(path, "50")
    client = FakeGmail()
    client.pages = [GmailHistoryExpired("expired")]
    client.message_pages = [(["m1"], "next")]
    with pytest.raises(RuntimeError, match="expired-history recovery"):
        sync_gmail(client, path, lambda _: None, max_pages=1)
    assert load_checkpoint(path).history_id == "50"
