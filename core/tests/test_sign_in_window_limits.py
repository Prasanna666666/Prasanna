"""BRW-01 and BRW-03: a window closed before signing in saves nothing, cookies the site changes during a read are kept, and no
WebSocket leaves either browser. Synthetic site on 127.0.0.1."""

from __future__ import annotations

import http.server
import threading
from pathlib import Path
from typing import ClassVar

import pytest
from test_site_sessions import CHROMIUM, HAVE_PLAYWRIGHT, KEY, owner_types_password

from atlas_core import site_sessions

pytestmark = pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")

SOCKET = "<script>new WebSocket('ws://' + location.host + '/socket')</script>"
LOGIN = (
    "<form method='post' action='/login'><input id='username' name='username'><input id='password' name='password' type='password'>"
    "<button id='submit'>Sign in</button></form>" + SOCKET
)
HOST = "127.0.0.1"


class Handler(http.server.BaseHTTPRequestHandler):
    seen: ClassVar[list[str]] = []

    def log_message(self, *args: object) -> None:
        pass

    def _send(self, body: str, cookie: str = "", location: str = "") -> None:
        self.send_response(303 if location else 200)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        self.seen.append(self.path)
        if self.path == "/login":
            self._send(LOGIN, "sid=visitor; Path=/")
        elif self.path == "/account":
            self._send("<p>Account</p>" + SOCKET, "sid=rotated; Path=/" if "sid=owner" in (self.headers.get("Cookie") or "") else "")
        else:
            self._send("")

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._send("", "sid=owner; Path=/", "/account")


@pytest.fixture
def site():
    Handler.seen = []
    server = http.server.ThreadingHTTPServer((HOST, 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _sign_in(root: Path, port: int, done) -> bool:
    url = f"http://{HOST}:{port}/login"
    return site_sessions.sign_in_interactively(root, HOST, url, [HOST], KEY, ["http"], CHROMIUM, headless=True, no_sandbox=True, done=done, port=port)


def test_closing_before_signing_in_saves_nothing(tmp_path: Path, site: int) -> None:
    assert _sign_in(tmp_path, site, lambda page: page.wait_for_timeout(500)) is False
    assert site_sessions.signed_in(tmp_path) == []
    assert "/socket" not in Handler.seen


def test_a_cookie_rotated_during_a_read_is_saved_and_no_socket_opens(tmp_path: Path, site: int) -> None:
    sites = site_sessions.SignedSites(tmp_path, enabled=True, key=lambda: KEY, executable=CHROMIUM, no_sandbox=True)
    profile = {
        "name": "local",
        "host": HOST,
        "login_fields": {},
        "port": site,
        "schemes": ["http"],
        "allowed_paths": ["/account"],
        "login_url": f"http://{HOST}:{site}/login",
    }
    sites.profiles = lambda: {HOST: site_sessions.SiteProfile(**{**profile, "schemes": frozenset({"http"}), "allowed_paths": ("/account",)})}
    assert _sign_in(tmp_path / "passes", site, owner_types_password) is True
    sites.read(f"http://{HOST}:{site}/account")
    state = site_sessions.load(tmp_path / "passes", HOST, KEY)
    assert state is not None and [c["value"] for c in state["cookies"] if c["name"] == "sid"] == ["rotated"]
    assert "/socket" not in Handler.seen
