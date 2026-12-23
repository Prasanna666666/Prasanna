"""Reviewer regressions R10 (synthetic data, 127.0.0.1 sockets only):
1. the sign-in link for Settings lands on /settings; 2. saving the unchanged documents folder keeps its index;
3. a separate photos folder is passed to the Core as the photos source; 4. a short upload is refused, not published."""

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import KEY

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_setup
from atlas_web import COOKIE, Handler, Site

from atlas_core.access import AllowAll
from atlas_core.documents import DocumentIndex


@pytest.fixture
def server(tmp_path):
    site = Site(tmp_path / "docs", save_topics=False)
    (tmp_path / "docs").mkdir()
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1], site, tmp_path
    httpd.shutdown()
    httpd.server_close()


def request(port, method, path, *, cookie=None, body=None, length=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1"}
    if cookie:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    if body is not None:
        headers["Content-Length"] = str(len(body) if length is None else length)
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    data = response.read()
    location = response.getheader("Location")
    conn.close()
    return response.status, data, location


# 1. sign-in link ------------------------------------------------------------------------------------------------------------------------------------
def test_the_settings_sign_in_link_lands_on_settings(server):
    port, site, _ = server
    status, _, location = request(port, "GET", f"/settings?token={site.token}")
    assert status == 303 and location == "/settings"


def test_the_home_sign_in_link_still_lands_on_home(server):
    port, site, _ = server
    status, _, location = request(port, "GET", f"/?token={site.token}")
    assert status == 303 and location == "/"


# 2. unchanged documents folder keeps its index ----------------------------------------------------------------------------------------------------
def test_reselecting_the_current_documents_folder_keeps_the_index(tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.txt").write_text("The archive says ORCHID.", encoding="utf-8")
    index = DocumentIndex(tmp_path / "index.db", KEY, root, "documents", access=AllowAll())
    try:
        index.scan()
        for _ in range(50):
            if index.run(5)["pending"] == 0:
                break
        assert any("ORCHID" in str(row) for row in index.search("documents", "orchid"))
        index.move_to(root)  # Settings saved with the same folder again
        assert any("ORCHID" in str(row) for row in index.search("documents", "orchid"))
    finally:
        index.close()


# 3. separate photos folder is the Core's photos source ----------------------------------------------------------------------------------------------
def test_a_separate_photos_folder_is_the_core_photos_source_and_documents_stay_documents(tmp_path, monkeypatch):
    docs, photos = tmp_path / "docs", tmp_path / "photos"
    docs.mkdir()
    photos.mkdir()
    seen = {}

    class Core:
        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_setup(command, socket_path, key_path, *rest, **kwargs):
        seen["command"] = command
        return Core()

    monkeypatch.setattr(atlas_core_setup, "setup", fake_setup)
    monkeypatch.setattr(atlas_core_setup.subprocess, "call", lambda *args, **kwargs: 0)
    website = ["--docs", str(docs), "--photos", str(photos), "--open"]
    assert atlas_core_setup.run(sys.executable, tmp_path / "core", website) == 0
    command = seen["command"]
    assert command[command.index("--documents-source") + 1] == f"documents={docs}"
    assert command[command.index("--photos-source") + 1] == f"photos={photos}"


# 4. short upload is refused --------------------------------------------------------------------------------------------------------------------------
def test_a_short_upload_is_refused_and_nothing_is_published(server):
    """The client declares 100 bytes and sends 10 then closes: the file must not be stored."""
    port, site, tmp = server
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest("POST", "/upload?name=short.txt")
    conn.putheader("Host", "127.0.0.1")
    conn.putheader("Cookie", f"{COOKIE}={site.token}")
    conn.putheader("Content-Length", "100")
    conn.endheaders()
    conn.sock.sendall(b"0123456789")
    conn.sock.shutdown(1)  # SHUT_WR: the body ends early
    response = conn.getresponse()
    response.read()
    conn.close()
    assert response.status >= 400
    assert not (tmp / "docs" / "short.txt").exists()
