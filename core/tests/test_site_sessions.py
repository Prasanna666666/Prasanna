"""Per-site sign-in passes: the owner signs in once, the app keeps the pass until sign-out. Synthetic local site on
127.0.0.1 with a fake account; the password is typed by the test acting as the owner and must never reach a saved file."""

from __future__ import annotations

import http.server
import os
import stat
import threading
from pathlib import Path

import pytest

from atlas_core import site_sessions
from atlas_core.browser_engine import PlaywrightBrowser

try:
    import playwright  # noqa: F401

    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False


def _chromium() -> str | None:
    """The browser the tests drive: ATLAS_TEST_CHROMIUM, else the pre-installed /opt/pw-browsers/chromium, else the Chromium
    that `playwright install chromium` put in Playwright's own default location (hosted CI). None skips the browser tests."""
    if os.environ.get("ATLAS_TEST_CHROMIUM"):
        return os.environ["ATLAS_TEST_CHROMIUM"]
    preinstalled = Path("/opt/pw-browsers/chromium")
    if preinstalled.exists():
        return str(preinstalled)
    if not HAVE_PLAYWRIGHT:
        return None
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        default = Path(pw.chromium.executable_path)
    return str(default) if default.exists() else None


CHROMIUM = _chromium()
pytestmark = pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")

PASSWORD = "fake-password-for-tests"
LOGIN = (
    "<html><body><form method='post' action='/login'>"
    "<input id='username' name='username'><input id='password' name='password' type='password'>"
    "<button id='submit' type='submit'>Log in</button></form></body></html>"
)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:  # keep test output quiet
        pass

    def _send(self, body: str, cookie: str | None = None, status: int = 200, location: str | None = None) -> None:
        self.send_response(status)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        if self.path == "/login":
            self._send(LOGIN)
        elif self.path == "/account":
            cookie = self.headers.get("Cookie") or ""
            self._send("<p>Signed in as owner</p>" if "sid=owner" in cookie else "<p>Signed out</p>")
        else:
            self._send("not found", status=404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        form = self.rfile.read(length).decode()
        if f"password={PASSWORD}" in form:
            self._send("", cookie="sid=owner-session; Path=/", status=303, location="/account")
        else:
            self._send("<p>Wrong password</p>")


@pytest.fixture(scope="module")
def site():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def owner_types_password(page: object) -> None:
    page.fill("#username", "owner")
    page.fill("#password", PASSWORD)
    page.click("#submit")
    page.wait_for_url("**/account")


KEY = os.urandom(32)


def test_store_keeps_one_owner_only_encrypted_file_per_site_and_sign_out_removes_it(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    site_sessions.save(root, "shop.example", {"cookies": [{"name": "sid", "value": "top-secret-cookie"}], "origins": []}, KEY)
    path = root / "shop.example.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert b"top-secret-cookie" not in path.read_bytes()  # encrypted on disk
    assert site_sessions.signed_in(root) == ["shop.example"]
    assert site_sessions.load(root, "shop.example", KEY)["cookies"][0]["name"] == "sid"
    assert site_sessions.sign_out(root, "shop.example") is True
    assert site_sessions.load(root, "shop.example", KEY) is None
    assert site_sessions.sign_out(root, "shop.example") is False
    assert site_sessions.signed_in(root) == []


def test_a_pass_opens_only_with_its_key_and_only_under_its_own_site(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    site_sessions.save(root, "shop.example", {"cookies": [{"name": "sid"}]}, KEY)
    assert site_sessions.load(root, "shop.example", os.urandom(32)) is None  # wrong key
    (root / "bank.example.json").write_bytes((root / "shop.example.json").read_bytes())  # copied under another name
    assert site_sessions.load(root, "bank.example", KEY) is None
    assert site_sessions.load(root, "shop.example", KEY) is not None


def test_without_the_keychain_nothing_is_saved_and_no_plain_text_fallback(tmp_path: Path) -> None:
    with pytest.raises(site_sessions.SessionError) as refused:
        site_sessions.default_key()
    assert refused.value.code == "keychain_unavailable"
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("bad", ["../etc", "Shop", "a/b", "", "x" * 300])
def test_bad_site_names_are_refused(tmp_path: Path, bad: str) -> None:
    with pytest.raises(site_sessions.SessionError) as refused:
        site_sessions.save(tmp_path, bad, {"cookies": []}, KEY)
    assert refused.value.code == "bad_site"


def test_owner_signs_in_once_and_the_app_stays_signed_in_until_sign_out(tmp_path: Path, site: str) -> None:
    root = tmp_path / "sessions"
    host = "127.0.0.1"
    saved = site_sessions.sign_in_interactively(
        root, host, f"{site}/login", [host], KEY, ["http"], CHROMIUM, headless=True, no_sandbox=True, done=owner_types_password
    )
    assert saved is True
    saved_bytes = (root / f"{host}.json").read_bytes()
    assert PASSWORD.encode() not in saved_bytes  # the app keeps the pass, never the password

    browser = PlaywrightBrowser([host], ["http"], CHROMIUM, True, None, session_state=site_sessions.merged_state(root, [host], KEY))
    try:
        browser.open(f"{site}/account")
        assert "Signed in as owner" in browser.open(f"{site}/account")[1]
    finally:
        browser.close()

    assert site_sessions.sign_out(root, host) is True
    browser = PlaywrightBrowser([host], ["http"], CHROMIUM, True, None, session_state=site_sessions.merged_state(root, [host], KEY))
    try:
        assert "Signed out" in browser.open(f"{site}/account")[1]
    finally:
        browser.close()


def test_without_a_saved_pass_the_engine_starts_signed_out(tmp_path: Path, site: str) -> None:
    browser = PlaywrightBrowser(["127.0.0.1"], ["http"], CHROMIUM, True, None, session_state=None)
    try:
        assert "Signed out" in browser.open(f"{site}/account")[1]
    finally:
        browser.close()


def test_sign_in_is_refused_for_a_host_not_allowed(tmp_path: Path, site: str) -> None:
    with pytest.raises(site_sessions.SessionError) as refused:
        site_sessions.sign_in_interactively(
            tmp_path, "127.0.0.1", f"{site}/login", ["example.invalid"], KEY, ["http"], CHROMIUM, headless=True, no_sandbox=True, done=owner_types_password
        )
    assert refused.value.code == "destination_not_allowed"
    assert site_sessions.signed_in(tmp_path) == []
