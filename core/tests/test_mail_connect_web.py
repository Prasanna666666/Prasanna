"""Gmail connection from the local website (MAIL-09 in docs/REQUIREMENTS.md): the form starts the sign-in, refuses a malformed client ID, never shows it again, and needs the site's sign-in cookie. Tested against a real server on 127.0.0.1 with a synthetic client ID; no request leaves the computer."""

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_web import COOKIE, Handler, Site

from atlas_core.provider_mail_connect import ProviderMailConnect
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
