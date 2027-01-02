"""The website is a thin client of the Core's one Gmail connector; it has no separate mail search or session."""

from __future__ import annotations

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atlas_page_web
from atlas_web import COOKIE, Handler, Site


class Core:
    def __init__(self) -> None:
        self.state = "not_connected"
        self.calls: list[tuple[str, dict]] = []
        self.account: str | None = None

    def mail(self, operation: str, body: dict) -> dict:
        self.calls.append((operation, body))
        if operation == "status":
            return {"status": self.state, "account": self.account, "last_check": None}
        if operation == "begin":
            self.state = "waiting"
            return {"authorization_url": "https://accounts.google.com/o/oauth2/auth?state=synthetic"}
        if operation == "disconnect":
            self.state, self.account = "not_connected", None
            return {"status": "not_connected"}
        raise AssertionError(f"unexpected Core mail operation: {operation}")


@pytest.fixture
def server(tmp_path):
    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    core = Core()
    site.core_link = core
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site, core
    httpd.shutdown()
    httpd.server_close()
    site.close()


def send(port, method, path, *, cookie=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1"}
    if cookie:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    conn.request(method, path, headers=headers)
    response = conn.getresponse()
    data = response.read()
    location = response.getheader("Location") or ""
    conn.close()
    return response.status, data, location


def test_documents_dashboard_refreshes_live_mail_evidence_while_visible():
    assert "documents" in atlas_page_web.LIVE_REFRESH_PAGES
    assert "p-documents" in atlas_page_web.LIVE_REFRESH_SCRIPT
    assert "delay=300000" in atlas_page_web.LIVE_REFRESH_SCRIPT  # MAIL-11: every five minutes while the page is visible


def test_connect_page_requires_the_website_sign_in_cookie(server):
    port, _, _ = server
    status, _, _ = send(port, "GET", "/mail/connect")
    assert status == 403


def test_connect_page_has_one_core_owned_sign_in_and_no_client_secret_form(server):
    port, site, core = server
    status, page, _ = send(port, "GET", "/mail/connect", cookie=site.token)
    assert status == 200
    assert b"Connect Gmail" in page
    assert b"client_id" not in page and b"client_secret" not in page
    assert b"Gmail is not connected on this computer" in page
    assert core.calls == [("status", {})]


def test_connect_starts_the_core_oauth_flow_and_waiting_state(server):
    port, site, core = server
    status, _, location = send(port, "POST", "/mail/connect", cookie=site.token)
    assert status == 303
    assert location.startswith("https://accounts.google.com/")
    assert core.calls[-1] == ("begin", {})
    status, page, _ = send(port, "GET", "/mail/connect", cookie=site.token)
    assert status == 200 and b"Waiting for Google" in page


def test_disconnect_uses_the_core_and_clears_the_single_connection(server):
    port, site, core = server
    core.state, core.account = "connected", "owner@example.test"
    status, page, _ = send(port, "GET", "/mail/connect", cookie=site.token)
    assert status == 200 and b"owner@example.test" in page
    status, _, location = send(port, "POST", "/mail/disconnect", cookie=site.token)
    assert status == 303 and location.startswith("/connections?notice=")
    assert core.calls[-1] == ("disconnect", {})
    assert core.state == "not_connected"


def test_separate_mail_search_and_read_pages_are_not_served(server):
    port, site, _ = server
    for path in ("/mail/gmail/read", "/mail/gmail/ask", "/mail/drafts", "/mail/attachment"):  # /mail is the one Mail screen (owner, 1 Jan 2027)
        status, _, _ = send(port, "GET", path, cookie=site.token)
        assert status == 404
    status, _, location = send(port, "GET", "/mail/gmail", cookie=site.token)
    assert status == 303 and location == "/home"
