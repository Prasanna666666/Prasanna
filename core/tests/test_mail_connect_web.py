"""The website exposes one Core-owned Gmail connection; it does not keep a second provider session."""

# ruff: noqa: I001  (the tools import depends on the test-only sys.path setup)

from __future__ import annotations

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import threading

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_connections_web import GMAIL_CONNECT, GMAIL_DISCONNECT
from atlas_web import COOKIE, Handler, Site


class CoreLink:
    def __init__(self):
        self.state = "not_connected"
        self.actions: list[str] = []

    def mail(self, action, payload):
        self.actions.append(action)
        if action == "status":
            return {
                "status": self.state,
                "account": "owner@example.invalid" if self.state == "connected" else "",
                "last_check": "2026-12-29T08:00:00+00:00",
                "last_check_saved": True,
            }
        if action == "begin":
            self.state = "waiting"
            return {"authorization_url": "https://accounts.google.com/o/oauth2/auth?state=synthetic"}
        if action == "disconnect":
            self.state = "not_connected"
            return {"status": self.state}
        raise AssertionError(action)

    def fetch(self, path):
        if path.endswith("/connectors"):
            return {"connectors": []}
        if path.endswith("/devices"):
            return {"devices": []}
        if path.endswith("/adapters"):
            return {"adapters": []}
        raise AssertionError(path)


@pytest.fixture
def server(tmp_path):
    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    site.core_link = CoreLink()
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site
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


def test_connections_page_requires_the_sign_in_cookie(server):
    port, _ = server
    assert send(port, "GET", "/connections")[0] == 403


def test_connections_page_shows_one_mail_grant_and_mandatory_attachment_review(server):
    port, site = server
    status, page, _ = send(port, "GET", "/connections", cookie=site.token)
    assert status == 200
    assert b"Connect Gmail" in page
    assert b"one Mail connection" in page
    assert b"every attachment is safety-reviewed" in page
    assert b"separate permission" not in page
    assert b"website sign-in" not in page
    assert not hasattr(site, "mail_connect")


def test_connect_and_disconnect_use_the_core_owned_sign_in(server):
    port, site = server
    status, _, location = send(port, "POST", GMAIL_CONNECT, cookie=site.token)
    assert status == 303 and location.startswith("https://accounts.google.com/")
    assert site.core_link.state == "waiting"
    status, page, _ = send(port, "GET", "/connections", cookie=site.token)
    assert status == 200 and b"Waiting for Google" in page

    site.core_link.state = "connected"
    status, page, _ = send(port, "GET", "/connections", cookie=site.token)
    assert status == 200 and b"owner@example.invalid" in page

    status, page, _ = send(port, "POST", GMAIL_DISCONNECT, cookie=site.token)
    assert status == 200 and b"Gmail is disconnected" in page
    assert site.core_link.state == "not_connected"
    assert site.core_link.actions.count("disconnect") == 1


def test_retired_browser_mail_search_and_connect_routes_are_gone(server):
    port, site = server
    status, _, location = send(port, "GET", "/mail", cookie=site.token)
    assert status == 303 and location == "/home"
    for path in ("/mail/gmail", "/mail/connect"):
        assert send(port, "GET", path, cookie=site.token)[0] == 404
    for path in ("/mail/connect", "/mail/disconnect", "/mail/gmail/ask", "/mail/gmail/answers"):
        assert send(port, "POST", path, cookie=site.token)[0] == 404


def test_gmail_connect_and_disconnect_require_the_sign_in_cookie(server):
    port, _ = server
    assert send(port, "POST", GMAIL_CONNECT)[0] == 403
    assert send(port, "POST", GMAIL_DISCONNECT)[0] == 403
