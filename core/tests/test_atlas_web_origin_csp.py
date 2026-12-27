"""Website hardening (SEC audit F2, F3, F4), tested against a real server on 127.0.0.1 with synthetic data only.

F2: the Content-Security-Policy allows inline scripts only with a per-response nonce, never 'unsafe-inline' in script-src.
F3: a POST whose Origin is present and is not this server's own origin is refused; a POST without Origin needs the session token.
F4: the token is compared with hmac.compare_digest, a wrong token is refused, and the token in the sign-in URL is not logged.
"""

import hmac
import re
import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_web import COOKIE, Handler, Site

SCRIPT_TAG = re.compile(rb"<script\b[^>]*>", re.IGNORECASE)


@pytest.fixture
def server(tmp_path):
    (tmp_path / "docs").mkdir()
    site = Site(tmp_path / "docs", save_topics=False)
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1], site, tmp_path
    httpd.shutdown()
    httpd.server_close()


def send(port, method, path, *, headers=None, body=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    all_headers = {"Host": "127.0.0.1"} | (headers or {})
    if body is not None:
        all_headers["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=all_headers)
    response = conn.getresponse()
    data = response.read()
    result = (response.status, data, dict(response.getheaders()))
    conn.close()
    return result


def cookie(site):
    return {"Cookie": f"{COOKIE}={site.token}"}


def script_src(csp: str) -> str:
    return next(part for part in csp.split(";") if part.strip().startswith("script-src")).strip()


def csp_nonce(csp: str) -> str:
    match = re.search(r"'nonce-([A-Za-z0-9_\-]+)'", script_src(csp))
    assert match, csp
    return match.group(1)


# F2: CSP nonce for inline scripts


def test_f2_script_src_has_no_unsafe_inline_and_carries_a_nonce(server):
    port, site, _ = server
    status, _, headers = send(port, "GET", "/home", headers=cookie(site))
    assert status == 200
    csp = headers["Content-Security-Policy"]
    assert "'unsafe-inline'" not in script_src(csp)
    assert "'unsafe-inline'" in csp.split("style-src")[1].split(";")[0]  # styles keep their exception
    csp_nonce(csp)


def test_f2_every_inline_script_on_the_page_carries_the_response_nonce(server):
    port, site, _ = server
    status, body, headers = send(port, "GET", "/home", headers=cookie(site))
    assert status == 200
    nonce = csp_nonce(headers["Content-Security-Policy"])
    inline = [tag for tag in SCRIPT_TAG.findall(body) if b" src=" not in tag]
    assert inline, "the home page is expected to carry inline scripts"
    for tag in inline:
        assert f'nonce="{nonce}"'.encode() in tag, tag


def test_f2_each_response_gets_a_fresh_nonce(server):
    port, site, _ = server
    first = csp_nonce(send(port, "GET", "/home", headers=cookie(site))[2]["Content-Security-Policy"])
    second = csp_nonce(send(port, "GET", "/home", headers=cookie(site))[2]["Content-Security-Policy"])
    assert first != second


def test_f2_a_non_html_response_still_has_a_policy_without_unsafe_inline(server):
    port, _, _ = server
    status, _, headers = send(port, "GET", "/static/fonts/fraunces-latin-wght.woff2")
    assert status == 200
    assert "'unsafe-inline'" not in script_src(headers["Content-Security-Policy"])


# F3: Origin check on POST


def test_f3_a_post_from_a_foreign_origin_is_refused_even_with_the_token(server):
    port, site, tmp = server
    headers = cookie(site) | {"Origin": "http://evil.example"}
    status, _, _ = send(port, "POST", "/upload?name=note.txt", headers=headers, body=b"x")
    assert status == 403
    assert not any((tmp / "docs").iterdir())


def test_f3_a_post_from_a_null_origin_is_refused(server):
    port, site, tmp = server
    headers = cookie(site) | {"Origin": "null"}
    assert send(port, "POST", "/upload?name=note.txt", headers=headers, body=b"x")[0] == 403
    assert not any((tmp / "docs").iterdir())


def test_f3_a_post_from_the_same_origin_is_accepted(server):
    port, site, tmp = server
    headers = cookie(site) | {"Origin": f"http://127.0.0.1:{port}"}
    status, _, _ = send(port, "POST", "/upload?name=note.txt", headers=headers, body=b"x")
    assert status == 200
    assert (tmp / "docs" / "note.txt").exists()


def test_f3_a_post_without_origin_is_accepted_with_the_token(server):
    port, site, tmp = server
    status, _, _ = send(port, "POST", "/upload?name=note.txt", headers=cookie(site), body=b"x")
    assert status == 200
    assert (tmp / "docs" / "note.txt").exists()


def test_f3_a_post_without_origin_and_without_the_token_is_refused(server):
    port, _, tmp = server
    assert send(port, "POST", "/upload?name=note.txt", body=b"x")[0] == 403
    assert not any((tmp / "docs").iterdir())


# F4: constant-time token comparison and no token in logs


def test_f4_the_token_is_compared_with_compare_digest(server, monkeypatch):
    port, site, _ = server
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    assert send(port, "GET", "/home", headers=cookie(site))[0] == 200
    assert calls, "the cookie check must use hmac.compare_digest"
    assert send(port, "GET", f"/?token={site.token}")[0] == 303
    assert len(calls) >= 2, "the sign-in link check must use hmac.compare_digest too"


def test_f4_a_wrong_query_token_is_refused(server):
    port, site, _ = server
    wrong = "x" * len(site.token)
    status, _, headers = send(port, "GET", f"/?token={wrong}")
    assert status == 403
    assert "Set-Cookie" not in headers


def test_f4_a_wrong_cookie_is_refused_with_compare_digest(server):
    port, site, _ = server
    wrong = "y" * len(site.token)
    assert send(port, "GET", "/home", headers={"Cookie": f"{COOKIE}={wrong}"})[0] == 403


def test_f4_the_token_in_the_sign_in_url_is_not_written_to_a_log(server, capfd):
    port, site, _ = server
    assert send(port, "GET", f"/?token={site.token}")[0] == 303
    assert send(port, "GET", "/nothing-here?token=wrong-token-value")[0] in (403, 404)
    captured = capfd.readouterr()
    assert site.token not in captured.out + captured.err
    assert "wrong-token-value" not in captured.out + captured.err
