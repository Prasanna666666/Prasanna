"""BRW-01..BRW-04 in the running website: the owner adds a site, signs in in the (here headless) window, reads a page with the
saved pass inside the profile's host, scheme, port and paths, and signs out. Synthetic site on 127.0.0.1 and a fake Keychain."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_compare_web as compare_web
from atlas_web import COOKIE, Handler, Site
from test_site_sessions import CHROMIUM, HAVE_PLAYWRIGHT, LOGIN, PASSWORD, owner_types_password

from atlas_core import macos, site_sessions

real_browser = pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")


class FakeKeychain:
    """Stands in for the `security` tool: items in memory."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}

    def __call__(self, args, **kwargs):
        if args[1] == "-i":
            words = kwargs["input"].split()
            self.items.setdefault(words[words.index("-s") + 1], words[words.index("-w") + 1])
            return subprocess.CompletedProcess(args, 0, "", "")
        value = self.items.get(args[args.index("-s") + 1])
        return subprocess.CompletedProcess(args, 0 if value else macos.NOT_FOUND, value or "", "")


class Shop(http.server.ThreadingHTTPServer):
    def __init__(self) -> None:
        self.seen: list[str] = []
        shop = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                return

            def _send(self, body: str, status: int = 200, headers: tuple[tuple[str, str], ...] = ()) -> None:
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body.encode())))
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self) -> None:
                shop.seen.append(self.path)
                if self.path == "/login":
                    return self._send(LOGIN)
                if self.path == "/account/leave":
                    return self._send("", 302, (("Location", "/private"),))
                signed = "sid=owner-session" in (self.headers.get("Cookie") or "")
                self._send("<p>Signed in as owner</p>" if signed else "<p>Signed out</p>")

            def do_POST(self) -> None:
                form = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if f"password={PASSWORD}" not in form:
                    return self._send("<p>Wrong password</p>")
                cookies = (("Set-Cookie", "sid=owner-session; Path=/"), ("Set-Cookie", "second=2; Path=/"), ("Location", "/account"))
                self._send("", 303, cookies)

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server_address[1]}"


@pytest.fixture
def shop():
    server = Shop()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def keychain(monkeypatch):
    fake = FakeKeychain()
    real = macos.KeychainItems
    monkeypatch.setattr(macos, "KeychainItems", lambda *a, **k: real("owner", fake))
    return fake


def profile(shop: Shop) -> str:
    fields = {"username": "#username", "password": "#password", "submit": "#submit"}
    item = {"name": "shop", "host": "127.0.0.1", "login_url": f"{shop.base}/login", "login_fields": fields}
    return json.dumps([{**item, "allowed_paths": ["/account"], "schemes": ["http"], "port": shop.server_address[1]}])


def sites_in(root: Path, shop: Shop, **options) -> site_sessions.SignedSites:
    root.mkdir(parents=True, exist_ok=True)
    (root / "profiles.json").write_text(profile(shop))
    return site_sessions.SignedSites(root, **{"enabled": True, "executable": CHROMIUM, "headless": True, "no_sandbox": True, **options})


@pytest.fixture
def web(tmp_path, shop):
    site = Site(tmp_path / "docs", save_topics=False)
    site.docs.mkdir()
    site.sites = sites_in(site.docs / ".atlas-sites", shop, done=owner_types_password)
    Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, form=None):
        link = HTTPConnection("127.0.0.1", server.server_address[1], timeout=90)
        headers = {"Cookie": f"{COOKIE}={site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        link.request("GET" if form is None else "POST", path, None if form is None else urlencode(form), headers)
        reply = link.getresponse()
        return reply.status, reply.read().decode()

    yield site, call
    server.shutdown()
    server.server_close()
    site.close()


@real_browser
def test_owner_signs_in_reads_and_signs_out_in_the_website(web, shop, keychain):
    site, call = web
    assert "Not signed in" in call("/sites")[1] and not shop.seen  # a visit opens nothing
    assert "window is opening" in call("/sites/sign-in", {"host": "127.0.0.1"})[1]
    site.sites.window.join(60)
    assert site.sites.last == ("127.0.0.1", "signed_in")
    assert "Sign out of 127.0.0.1" in call("/sites")[1]
    assert "Signed in as owner" in call("/sites/read", {"url": f"{shop.base}/account"})[1]
    held = [p.read_bytes() for p in site.sites.root.rglob("*") if p.is_file()]
    assert held and not any(PASSWORD.encode() in b or b"owner-session" in b for b in held)
    assert list(keychain.items) == ["atlas-browser-session-key"]

    del shop.seen[:]
    other_port = f"http://127.0.0.1:{shop.server_address[1] + 1}/account"
    for url in (f"{shop.base}/private", other_port, shop.base.replace("http:", "https:") + "/account", "https://example.org/account"):
        assert "Signed in as owner" not in call("/sites/read", {"url": url})[1]
    assert not shop.seen
    assert "Signed in as owner" not in call("/sites/read", {"url": f"{shop.base}/account/leave"})[1]
    assert "/private" not in shop.seen  # a redirect off the allowed paths is not followed

    assert "pass is deleted" in call("/sites/sign-out", {"host": "127.0.0.1"})[1]
    assert not list((site.sites.root / "passes").iterdir())
    assert "not signed in" in call("/sites/read", {"url": f"{shop.base}/account"})[1]


def test_without_the_keychain_no_window_opens_and_nothing_is_saved(tmp_path, shop):
    def missing() -> bytes:
        raise site_sessions.SessionError("keychain_unavailable")

    sites = sites_in(tmp_path / "s", shop, key=missing)
    page = compare_web.sites_post(sites, "/sites/sign-in", {"host": "127.0.0.1"})
    assert "nothing is saved" in page and sites.window is None and not shop.seen
    assert not (sites.root / "passes").exists()


def test_site_sign_in_is_off_by_default(tmp_path, shop, monkeypatch):
    monkeypatch.delenv(compare_web.SITES_SWITCH, raising=False)
    assert compare_web.signed_sites(tmp_path).enabled is False
    sites = sites_in(tmp_path / "s", shop, enabled=False)
    for path in ("/sites/add", "/sites/sign-in", "/sites/read"):
        assert "turned off" in compare_web.sites_post(sites, path, {"host": "127.0.0.1", "url": f"{shop.base}/account"})
    assert sites.window is None and not shop.seen


def test_an_added_site_is_any_page_over_https_on_443_and_only_if_public(tmp_path):
    sites = site_sessions.SignedSites(tmp_path, enabled=True, resolve=lambda host: ["93.184.216.34" if host == "shop.example.org" else "10.0.0.5"])
    sites.add("shop.example.org")
    added = sites.profiles()["shop.example.org"]
    assert added.permits("https://shop.example.org/any/page") and not added.permits("https://shop.example.org:8443/")
    assert not added.permits("http://shop.example.org/")
    with pytest.raises(site_sessions.SessionError):
        sites.add("intranet.example.org")
    assert list(sites.profiles()) == ["shop.example.org"]
    (tmp_path / "profiles.json").write_text("{broken")
    with pytest.raises(site_sessions.SessionError) as refused:
        sites.profiles()
    assert refused.value.code == "bad_profiles"
