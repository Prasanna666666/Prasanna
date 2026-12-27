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
        return {
            "grants": [{"source_type": "documents", "revoked": False}],
            "sources": [{"source_type": "documents", "os_access": "granted"}],
            "explanation": {},
        }

    def enable_sources(self, sources, nonce):
        self.calls.append((sources, nonce))
        return {
            "grants": [{"source_type": "documents", "revoked": False}],
            "sources": [{"source_type": "documents", "os_access": "granted"}],
            "explanation": {},
        }


def link_with(client):
    return atlas_core_link.CoreLink(client)


def test_the_page_says_nothing_can_be_turned_on_without_the_core():
    html = consent_web.page(None, connected=False)
    assert "not connected" in html and "/consent/enable" not in html


def test_an_offer_is_made_only_for_sources_not_already_on():
    state = {"grants": [{"source_type": "documents", "revoked": False}], "sources": [{"source_type": "documents", "os_access": "granted"}]}
    html = consent_web.page(state, connected=True)
    assert "documents: on" in html and "Allow your documents" not in html


def test_a_revoked_grant_is_not_counted_as_on():
    assert consent_web.active_sources({"grants": [{"source_type": "documents", "revoked": True}]}) == set()
    assert consent_web.active_sources(None) == set()


def test_only_documents_finance_health_and_photos_can_be_turned_on_through_the_link():
    client = FakeClient()
    link = link_with(client)
    assert link.enable("mail", "abcdefgh12345678") is None
    assert link.enable("contacts", "abcdefgh12345678") is None
    assert client.calls == []
    for source in ("finance", "health", "photos"):
        assert link.enable(source, "abcdefgh12345678") is not None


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
        AtlasClient, "_json", lambda self, method, target, body=None, **kw: seen.update(method=method, target=target, body=body, nonce=kw.get("nonce")) or {}
    )
    AtlasClient.enable_sources(client, ["documents"], "abcdefgh12345678")
    assert seen == {"method": "POST", "target": "/v1/consent", "body": {"sources": ["documents"]}, "nonce": "abcdefgh12345678"}  # signed, never overwritten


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
    assert status == 200 and b"Permission choice recorded." in body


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


class IndexClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.posts = []

    def post_json(self, target, body):
        self.posts.append((target, body))
        return {"state": "idle", "indexed": 0, "total": 0, "newest_indexed": None, "failed": [], "paused": None, "sources": []}


def test_the_index_button_is_not_on_home_even_when_the_core_is_connected():
    import atlas_home_web

    class Site:
        docs = None
        core_link = None

        def files(self):
            return []

    site = Site()
    assert b"Index now" not in atlas_home_web.home_page(site)
    site.core_link = link_with(IndexClient())
    assert b"action='/index/run'" not in atlas_home_web.home_page(site)  # Home is the chat only; indexing stays on the Settings page


def test_the_index_button_asks_the_core_to_index_and_says_so(server):
    port, site, _ = server
    client = IndexClient()
    site.core_link = link_with(client)
    status, _, location = call(port, "POST", "/index/run", site.token)
    assert status == 303 and location.startswith("/home?notice=")
    assert client.posts == [("/v1/index/run", {})]


def test_the_index_button_without_the_core_says_it_did_not_start(server):
    port, site, _ = server
    site.core_link = None
    status, _, location = call(port, "POST", "/index/run", site.token)
    assert status == 303 and ("did+not+start" in location or "did%20not%20start" in location)


def test_the_core_index_run_asks_each_index_to_scan_and_reports_status(tmp_path):
    from atlas_core.consent import ConsentService

    class Index:
        def __init__(self):
            self.requested = 0

        def request_scan(self):
            self.requested += 1

        def coverage(self):
            return {
                "total": 0,
                "searched": 0,
                "pending": 0,
                "unsupported": 0,
                "failed": 0,
                "missing_timestamps": 0,
                "reasons": {},
                "failed_reasons": {},
                "scan_complete": False,
                "paused": None,
                "arrivals_queued": 0,
                "newest_ts": None,
                "complete": False,
            }

    class Access:
        def permitted(self, source_type):
            return source_type != "mail"

        def grant_id(self, source_type):
            return None

        def retain_granted(self, observed):
            return set()

        def consent_state(self):
            return {"grants": [], "sources": [], "explanation": {}}

    photos, mail = Index(), Index()
    service = ConsentService(None, Access(), {"photos": photos, "mail": mail})
    report = service.request_index_run()
    assert photos.requested == 1 and mail.requested == 0  # only sources the owner can still access
    assert "sources" in report


def test_the_index_run_also_makes_each_permitted_folder_watcher_due_at_once(tmp_path):
    from atlas_core.consent import ConsentService

    looked = []

    class Access:
        def permitted(self, source_type):
            return source_type == "documents"

        def grant_id(self, source_type):
            return None

        def retain_granted(self, observed):
            return set()

        def consent_state(self):
            return {"grants": [], "sources": [], "explanation": {}}

    service = ConsentService(None, Access(), {"documents": object(), "mail": object()}, look_now=looked.append)
    service.request_index_run()
    assert looked == ["documents"]  # the document folder is checked now; a source the owner cannot access is not
