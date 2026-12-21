"""The website's Get Started consent for documents, through the Core's consent route (API 1.1). Synthetic only: a fake link and client,
and a real local server with the same sign-in as the security tests."""

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

import atlas_consent_web as consent_web
import atlas_core_link
from atlas_web import COOKIE, Handler, Site


class FakeClient:
    def __init__(self):
        self.calls = []

    def get(self, target):
        return {"grants": [{"source_type": "documents", "revoked": False}], "sources": [], "explanation": {}}

    def enable_sources(self, sources, nonce):
        self.calls.append((sources, nonce))
        return {"grants": [{"source_type": "documents", "revoked": False}], "sources": [], "explanation": {}}


def link_with(client):
    return atlas_core_link.CoreLink(client)


def test_the_page_says_nothing_can_be_turned_on_without_the_core():
    html = consent_web.page(None, connected=False)
    assert "not connected" in html and "/consent/enable" not in html


def test_an_offer_is_made_only_for_sources_not_already_on():
    state = {"grants": [{"source_type": "documents", "revoked": False}]}
    html = consent_web.page(state, connected=True)
    assert "documents: on" in html and "Allow your documents" not in html


def test_a_revoked_grant_is_not_counted_as_on():
    assert consent_web.active_sources({"grants": [{"source_type": "documents", "revoked": True}]}) == set()
    assert consent_web.active_sources(None) == set()


def test_only_documents_finance_and_health_can_be_turned_on_through_the_link():
    client = FakeClient()
    link = link_with(client)
    assert link.enable("photos", "abcdefgh12345678") is None
    assert link.enable("mail", "abcdefgh12345678") is None
    assert client.calls == []
    assert link.enable("finance", "abcdefgh12345678") is not None
    assert link.enable("health", "abcdefgh12345678") is not None


def test_a_bad_nonce_is_refused_before_anything_is_sent():
    client = FakeClient()
    link = link_with(client)
    assert link.enable("documents", "short") is None
    assert link.enable("documents", "has spaces here") is None
    assert client.calls == []


def test_a_documents_consent_sends_one_request_with_a_fresh_nonce():
    client = FakeClient()
    link = link_with(client)
    nonce = consent_web.new_nonce()
    assert link.enable("documents", nonce) is not None
    assert client.calls == [(["documents"], nonce)]


def test_the_client_sends_the_nonce_as_a_header_on_the_consent_path(monkeypatch):
    from atlas_client import AtlasClient

    seen = {}
    client = AtlasClient.__new__(AtlasClient)
    monkeypatch.setattr(
        AtlasClient, "_json", lambda self, method, target, body=None, **kw: seen.update(method=method, target=target, body=body, extra=kw.get("extra")) or {}
    )
    AtlasClient.enable_sources(client, ["documents"], "abcdefgh12345678")
    assert seen == {"method": "POST", "target": "/v1/consent", "body": {"sources": ["documents"]}, "extra": {"x-atlas-nonce": "abcdefgh12345678"}}


@pytest.fixture
def server(tmp_path):
    site = Site(tmp_path / "docs", save_topics=False)
    (tmp_path / "docs").mkdir()
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site, None
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, cookie, body=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1", "Cookie": f"{COOKIE}={cookie}"}
    if body is not None:
        headers.update({"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(body))})
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    data, location = response.read(), response.getheader("Location")
    conn.close()
    return response.status, data, location


def test_the_consent_route_turns_documents_on_and_says_so(server):
    port, site, _ = server
    client = FakeClient()
    site.core_link = link_with(client)
    status, _, location = call(port, "POST", "/consent/enable", site.token, b"source=documents")
    assert status == 303 and location == "/consent?notice=ok"
    assert client.calls and client.calls[0][0] == ["documents"]
    status, body, _ = call(port, "GET", "/consent?notice=ok", site.token)
    assert status == 200 and b"Turned on." in body


def test_without_the_core_the_consent_route_refuses_and_turns_nothing_on(server):
    port, site, _ = server
    site.core_link = None
    status, _, location = call(port, "POST", "/consent/enable", site.token, b"source=documents")
    assert status == 303 and location == "/consent?notice=refused"


def test_consent_is_not_reachable_without_the_sign_in(server):
    port, _, _ = server
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/consent", headers={"Host": "127.0.0.1"})
    assert conn.getresponse().status == 403
