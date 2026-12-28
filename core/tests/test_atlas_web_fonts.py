"""Website fonts are shipped in the repository and served from 127.0.0.1 only. Nothing the site loads comes from another host.
Tested against a real server with synthetic files only."""

import re
import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_style import CSS
from atlas_web import COOKIE, FONT_FILES, Handler, Site

FONTS_DIR = Path(__file__).resolve().parents[1] / "tools" / "static" / "fonts"
OUTSIDE_URL = re.compile(r"""(?:src|href|action)\s*=\s*["']?\s*(?:https?:)?//|url\(\s*["']?\s*(?:https?:)?//|@import""", re.IGNORECASE)


@pytest.fixture
def server(tmp_path):
    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1], site
    httpd.shutdown()
    httpd.server_close()


def get(port, path, *, cookie=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1"}
    if cookie:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    conn.request("GET", path, headers=headers)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, data


def test_both_fonts_are_shipped_with_their_open_licences():
    for name in ("inter-latin-wght.woff2", "fraunces-latin-wght.woff2"):
        data = (FONTS_DIR / name).read_bytes()
        assert data[:4] == b"wOF2", name
    assert (FONTS_DIR / "LICENSE-Inter.txt").read_text().find("SIL Open Font License") >= 0
    assert (FONTS_DIR / "LICENSE-Fraunces.txt").read_text().find("SIL Open Font License") >= 0


def test_the_font_routes_serve_the_repository_files_without_a_sign_in(server):
    port, _ = server
    for path, filename in FONT_FILES.items():
        status, body = get(port, path)
        assert status == 200, path
        assert body == filename.read_bytes(), path


def test_no_other_static_path_is_served(server):
    port, site = server
    for path in (
        "/static/fonts/../../atlas_web.py",
        "/static/fonts/%2e%2e/%2e%2e/atlas_web.py",
        "/static/fonts/LICENSE-Inter.txt",
        "/static/atlas_web.py",
    ):
        status, body = get(port, path, cookie=site.token)
        assert status != 200 or b"import" not in body, path
        assert b"from atlas_shell" not in body, path


def test_the_stylesheet_names_only_the_local_font_files():
    urls = re.findall(r"url\(([^)]*)\)", CSS)
    assert urls, "the font faces must be declared"
    for url in urls:
        assert url.strip("\"' ") in FONT_FILES, url
    assert "@import" not in CSS


def test_the_stylesheet_loads_nothing_from_outside_the_page():
    assert not re.search(r"(?:https?:)?//", CSS)


def test_pages_name_no_outside_host(server):
    port, site = server
    for path in ("/home", "/photos/index", "/pages/health", "/pages/money", "/pages/travel", "/health?view=records", "/finance?view=records", "/mail/drafts"):
        status, body = get(port, path, cookie=site.token)
        assert status == 200, path
        text = body.decode("utf-8")
        assert not OUTSIDE_URL.search(text), path
        assert "https://" not in text and "http://" not in text, path
