"""Gmail connection from the local website (MAIL-09 in docs/REQUIREMENTS.md): the form starts the sign-in, refuses a malformed client ID, never shows it again, and needs the site's sign-in cookie. Tested against a real server on 127.0.0.1 with a synthetic client ID; no request leaves the computer."""

import base64
import json
import sys
import threading
from email.message import EmailMessage
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_web import COOKIE, Handler, Site

from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import DesktopMailOAuth
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SYNTHETIC_CLIENT = "123456789-synthetic.apps.googleusercontent.com"


@pytest.fixture
def server(tmp_path):
    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    site.mail_connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch()))
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site
    site.mail_connect.close()
    httpd.shutdown()
    httpd.server_close()


def send(port, method, path, *, cookie=None, form=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1"}
    if cookie:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    body = None
    if form is not None:
        body = "&".join(f"{k}={quote(v)}" for k, v in form.items()).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    data = response.read()
    location = response.getheader("Location") or ""
    conn.close()
    return response.status, data, location


def test_the_connect_page_needs_the_sign_in_cookie(server):
    port, _ = server
    status, _, _ = send(port, "GET", "/mail/connect")
    assert status == 403


def test_the_connect_page_shows_the_form_and_not_connected(server):
    port, site = server
    status, page, _ = send(port, "GET", "/mail/connect", cookie=site.token)
    assert status == 200
    assert b"action='/mail/connect'" in page and b"name='client_id'" in page
    assert b"Gmail is not connected" in page


def test_an_empty_client_id_is_refused_with_a_notice_and_no_sign_in(server):
    port, site = server
    status, _, location = send(port, "POST", "/mail/connect", cookie=site.token, form={"client_id": ""})
    assert status == 303
    assert location.startswith("/mail/connect?notice=")
    assert "accounts.google.com" not in location


def test_a_malformed_client_id_is_refused_and_not_echoed(server):
    port, site = server
    status, _, location = send(port, "POST", "/mail/connect", cookie=site.token, form={"client_id": "not-a-client-id"})
    assert status == 303
    assert location.startswith("/mail/connect?notice=")
    assert "not-a-client-id" not in location


def test_a_valid_client_id_starts_the_google_sign_in_and_shows_waiting(server):
    port, site = server
    status, _, location = send(port, "POST", "/mail/connect", cookie=site.token, form={"client_id": SYNTHETIC_CLIENT})
    assert status == 303
    assert location.startswith("https://accounts.google.com/")
    assert SYNTHETIC_CLIENT in location and "state=" in location
    status, page, _ = send(port, "GET", "/mail/connect", cookie=site.token)
    assert status == 200
    assert b"Waiting for Google" in page
    assert SYNTHETIC_CLIENT.encode() not in page


def test_connect_wait_complete_ask_from_home_disconnect_and_reconnect(tmp_path):
    """MAIL-09: the whole owner journey through the served pages. The Google token and Gmail replies are fake; the sign-in comes back over the real loopback receiver."""
    raw = EmailMessage()
    raw["Subject"], raw["From"], raw["To"] = "Boiler service", "Amy <amy@example.invalid>", "owner@example.invalid"
    raw["Date"] = "Mon, 02 Mar 2026 09:00:00 +0000"
    raw.set_content("The synthetic boiler service is booked.")
    encoded = base64.urlsafe_b64encode(raw.as_bytes()).decode().rstrip("=")
    asked = []

    def token(method, url, headers, body, *, require_public, before_send):
        reply = {"scope": "https://www.googleapis.com/auth/gmail.readonly", "access_token": "syntheticToken", "expires_in": 1800, "token_type": "Bearer"}
        return 200, json.dumps(reply).encode()

    def gmail(method, path, headers, body, *, require_public, before_send):
        asked.append(path)
        return 200, json.dumps({"messages": [{"id": "idA1"}]} if "/messages?" in path else {"id": "idA1", "raw": encoded}).encode()

    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    sessions = ProviderMailSession(ProviderMailSearch(transport=gmail))
    site.mail_connect = ProviderMailConnect(sessions, new_oauth=lambda: DesktopMailOAuth(transport=token))
    handler = type("FlowHandler", (Handler,), {"site": site})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]

    def page(path, form=None):
        status, data, location = send(port, "GET" if form is None else "POST", path, cookie=site.token, form=form)
        if status == 303 and location.startswith("/"):
            return page(location)
        assert status == 200, (path, status)
        return data.decode()

    def sign_in():
        status, _, location = send(port, "POST", "/mail/connect", cookie=site.token, form={"client_id": SYNTHETIC_CLIENT})
        assert status == 303 and location.startswith("https://accounts.google.com/")
        waiting = page("/mail/connect")
        assert "Waiting for Google" in waiting and "Cancel sign-in" in waiting and "Check again" in waiting
        asked_google = parse_qs(urlsplit(location).query)
        back = urlsplit(asked_google["redirect_uri"][0])
        browser = HTTPConnection("127.0.0.1", back.port, timeout=10)
        browser.request("GET", back.path + "?" + urlencode({"state": asked_google["state"][0], "code": "synthetic-code"}))
        assert browser.getresponse().status == 200
        browser.close()
        deadline = monotonic() + 5
        while "Waiting for Google" in (connected := page("/mail/connect")) and monotonic() < deadline:
            sleep(0.02)
        assert "Gmail is connected" in connected and "chat box on Home" in connected
        assert "Disconnect Gmail" in connected and "Reconnect Gmail" in connected

    def ask():
        return page("/chat", {"q": "emails about boiler", "also_gmail": "1"})

    try:
        first = page("/mail")
        assert "href='/mail/connect'>Connect Gmail</a>" in first and "href='/mail/drafts'>Open drafts</a>" in first
        sign_in()
        assert "href='/mail/connect'>Disconnect or reconnect Gmail</a>" in page("/mail")
        answer = ask()
        assert "Gmail message ID idA1" in answer and "Sent to Gmail: boiler" in answer
        gone = page("/mail/disconnect", {})
        assert "Gmail is not connected on this computer" in gone and "Gmail is disconnected." in gone and "Disconnect Gmail</button>" not in gone
        assert not sessions.connected("owner", "gmail")
        sent = len(asked)
        assert "Gmail message ID" not in send(port, "POST", "/chat", cookie=site.token, form={"q": "emails about boiler", "also_gmail": "1"})[1].decode()
        assert len(asked) == sent and "href='/mail/connect'>Connect Gmail</a>" in page("/mail")
        sign_in()
        assert "Gmail message ID idA1" in ask()
    finally:
        httpd.shutdown()
        httpd.server_close()
        site.close()


def test_disconnect_needs_the_sign_in_cookie(server):
    port, _ = server
    status, _, _ = send(port, "POST", "/mail/disconnect", form={})
    assert status == 403
