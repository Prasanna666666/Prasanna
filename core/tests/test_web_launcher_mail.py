"""The website sends every ordinary chat question to the Core; it has no Gmail-specific chat branch."""

from __future__ import annotations

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atlas_web
from atlas_web import COOKIE, Handler, Site


class Core:
    def __init__(self) -> None:
        self.state = "connected"
        self.calls: list[tuple[str, dict]] = []

    def fetch(self, path: str) -> dict:
        return {}  # the Home and Connections pages read the Core's switches and connected apps; none here

    def mail(self, operation: str, body: dict) -> dict:
        self.calls.append((operation, body))
        if operation == "status":
            return {"status": self.state, "account": "owner@example.test", "last_check": None}
        if operation == "begin":
            self.state = "waiting"
            return {"authorization_url": "https://accounts.google.com/o/oauth2/auth?state=synthetic"}
        if operation == "disconnect":
            self.state = "not_connected"
            return {"status": "not_connected"}
        raise AssertionError(f"unexpected Core mail operation: {operation}")


@pytest.fixture
def server(tmp_path, monkeypatch):
    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    core = Core()
    site.core_link = core
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(atlas_web.chat_web, "start", lambda _link, question, **options: calls.append((question, options)) or "task123")
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site, core, calls
    httpd.shutdown()
    httpd.server_close()
    site.close()


def request(port, method, path, *, cookie=None, form=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1"}
    if cookie:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    body = None
    if form is not None:
        body = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    data = response.read()
    location = response.getheader("Location") or ""
    conn.close()
    return response.status, data, location


def test_chat_sends_gmail_questions_to_the_core_chat_pipeline(server):
    port, site, core, calls = server
    status, _, location = request(port, "POST", "/chat", cookie=site.token, form={"q": "Find the latest email from my boiler supplier"})
    assert status == 303 and location == "/home?task=task123"
    assert calls == [("Find the latest email from my boiler supplier", {"follow": "", "temporary": False})]
    assert core.calls == []  # the website does not open a second Gmail session or run a Gmail-specific answer


def test_the_home_form_has_no_separate_gmail_or_per_question_web_mode(server):
    port, site, _, _ = server
    status, page, _ = request(port, "GET", "/home", cookie=site.token)
    assert status == 200
    assert b"also_gmail" not in page and b"also_web" not in page


def test_no_separate_mail_search_read_or_attachment_pages_are_served(server):
    port, site, _, _ = server
    for path in ("/mail/gmail/read", "/mail/gmail/ask", "/mail/drafts", "/mail/attachment"):  # /mail is the one Mail screen (owner, 1 Jan 2027)
        status, _, _ = request(port, "GET", path, cookie=site.token)
        assert status == 404
    status, _, location = request(port, "GET", "/mail/gmail", cookie=site.token)
    assert status == 303 and location == "/home"


def test_connections_page_reads_the_single_core_owned_gmail_state(server):
    port, site, core, _ = server
    status, page, _ = request(port, "GET", "/connections", cookie=site.token)
    assert status == 200
    assert b"Connected" in page and b"owner@example.test" in page
    assert b"Website sign-in:" not in page and b"Core sign-in for answers:" not in page
    assert core.calls == [("status", {})]


def test_a_page_can_neither_be_rebased_nor_post_its_forms_elsewhere(server):
    port, site, _, _ = server
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", "/home", headers={"Cookie": f"{COOKIE}={site.token}"})
    policy = connection.getresponse().getheader("Content-Security-Policy")
    connection.close()
    assert "base-uri 'none'" in policy and "form-action 'self' https://accounts.google.com" in policy  # Google: the one sign-in redirect
