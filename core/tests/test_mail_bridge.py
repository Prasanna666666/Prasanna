"""The Apple Mail bridge against the connector profile, on SYNTHETIC messages. Nothing here opens a real mailbox."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

from atlas_core import mail_search
from atlas_core.mail_bridge import MailBridge
from tests.test_mail_search import message  # the synthetic message builder


@pytest.fixture
def bridge(tmp_path):
    msgs = [
        message("m1", "alice@example.invalid", "2026-03-01T09:00:00Z", "Plan", "Budget notes.", [("plan.txt", "text/plain", b"Travel allowance 4200")]),
        message("m2", "bob@example.invalid", "2026-04-10T12:00:00Z", "Lunch", "Tuesday?"),
    ]
    b = MailBridge(lambda: list(msgs), mail_search.AttachmentIndex(tmp_path / "idx", os.urandom(32)))
    b.start()
    yield b
    b.stop()


def call(bridge, path, method="GET", token=None):
    request = urllib.request.Request(bridge.address + path, method=method, data=b"{}" if method == "POST" else None)
    request.add_header("Authorization", f"Bearer {bridge.token if token is None else token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_ping_and_token(bridge):
    assert call(bridge, "/atlas/v1/ping") == (200, {"ok": True})
    assert call(bridge, "/atlas/v1/ping", token="wrong")[0] == 401


def test_search_with_sort_and_attachment_text(bridge):
    status, body = call(bridge, "/atlas/v1/read/search?q=allowance&attachments=1")
    assert status == 200 and [h["id"] for h in body["hits"]] == ["m1"]
    status, body = call(bridge, "/atlas/v1/read/search?q=example&sort=sender&desc=0")
    assert [h["id"] for h in body["hits"]] == ["m1", "m2"]


def test_bad_query_is_a_code(bridge):
    status, body = call(bridge, "/atlas/v1/read/search?q=")
    assert status == 400 and body == {"error": "empty_query"}


def test_no_actions_so_nothing_is_sent_moved_drafted_or_deleted(bridge):
    assert call(bridge, "/atlas/v1/read/search?q=x", method="POST")[0] == 404
    assert call(bridge, "/atlas/v1/act/send", method="POST")[0] == 404
    assert call(bridge, "/atlas/v1/read/drafts")[0] == 404


def test_mailbox_failure_is_a_code_not_a_message(tmp_path):
    def broken():
        raise OSError("/private/path/to/mail: permission denied")

    b = MailBridge(broken, None)
    b.start()
    try:
        status, body = call(b, "/atlas/v1/read/search?q=x")
    finally:
        b.stop()
    assert status == 503 and body == {"error": "mail_unavailable"}
    assert "private" not in json.dumps(body)
