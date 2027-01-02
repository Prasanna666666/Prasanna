"""Document website security rules (SEC-01 Host, SEC-02 sign-in cookie, DOC-02 safe upload names in docs/REQUIREMENTS.md), tested against a real server
on 127.0.0.1 with synthetic files only."""

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_web import COOKIE, Handler, Site, safe_name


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


def request(port, method, path, *, host="127.0.0.1", cookie=None, body=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": host}
    if cookie:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    if body is not None:
        headers["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, data


def test_a_host_other_than_localhost_is_refused_even_with_the_right_token(server):
    port, site, _ = server
    status, _ = request(port, "GET", f"/?token={site.token}", host="evil.example")
    assert status == 403


def test_localhost_with_the_token_gets_the_cookie_and_then_the_page(server):
    port, site, _ = server
    status, _ = request(port, "GET", f"/?token={site.token}")
    assert status == 303
    status, body = request(port, "GET", "/home", cookie=site.token)
    assert status == 200 and b"<form" in body


def test_a_request_without_the_cookie_is_refused(server):
    port, _, _ = server
    assert request(port, "GET", "/")[0] == 403
    assert request(port, "GET", "/photos")[0] == 403
    assert request(port, "GET", "/photos/index")[0] == 403


def test_a_wrong_cookie_is_refused(server):
    port, _, _ = server
    assert request(port, "GET", "/", cookie="not-the-token")[0] == 403


def test_uploads_keep_only_allowed_types_and_stay_inside_the_folder(server):
    port, site, tmp = server
    assert safe_name("../../etc/passwd") is None
    assert safe_name("notes.exe") is None
    assert safe_name("../../x.txt") == "x.txt"
    assert safe_name(r"a/b\c.md") == "b_c.md"  # separators are replaced, so no folder is named
    # a traversal attempt is stored as a sanitised name inside the documents folder only
    status, _ = request(port, "POST", "/upload?name=..%2F..%2Fescape.txt", cookie=site.token, body=b"hello")
    assert status == 200
    assert (tmp / "docs" / "escape.txt").exists()
    assert not (tmp / "escape.txt").exists()


def test_a_refused_upload_type_and_an_empty_upload_store_nothing(server):
    port, site, tmp = server
    assert request(port, "POST", "/upload?name=evil.exe", cookie=site.token, body=b"x")[0] == 400
    assert request(port, "POST", "/upload?name=empty.txt", cookie=site.token, body=b"")[0] == 413
    assert not any((tmp / "docs").iterdir())


def test_an_upload_of_a_name_already_in_the_folder_is_refused_and_the_original_is_kept(server):
    """Review finding 1 (DOC-02): a second upload with the same name must not replace the owner's file. The refusal says why."""
    port, site, tmp = server
    original = b"owner lease: signed copy"
    assert request(port, "POST", "/upload?name=lease.txt", cookie=site.token, body=original)[0] == 200
    status, reply = request(port, "POST", "/upload?name=lease.txt", cookie=site.token, body=b"a different synthetic lease")
    assert status == 409 and b"already in your folder" in reply and b"Nothing was changed" in reply
    assert (tmp / "docs" / "lease.txt").read_bytes() == original
    assert sorted(p.name for p in (tmp / "docs").iterdir()) == ["lease.txt"]


def test_an_upload_without_the_cookie_is_refused_and_stores_nothing(server):
    port, _, tmp = server
    assert request(port, "POST", "/upload?name=note.txt", body=b"x")[0] == 403
    assert not any((tmp / "docs").iterdir())
