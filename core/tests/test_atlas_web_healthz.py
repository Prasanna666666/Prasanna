"""Observability 5 (website side). GET /healthz on the local website answers {"ok": true} with no-store and no sign-in, so a liveness probe needs no
cookie or token and learns nothing else. Synthetic data only."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest
from atlas_web import Handler, Site


@pytest.fixture
def port(tmp_path):
    site = Site(tmp_path / "docs", save_topics=False)
    (tmp_path / "docs").mkdir()
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def test_healthz_answers_ok_only_without_a_cookie_or_token(port):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/healthz", headers={"Host": "127.0.0.1"})
    response = conn.getresponse()
    body = response.read()
    conn.close()
    assert response.status == 200
    assert json.loads(body) == {"ok": True} and body.strip() == b'{"ok": true}'
    assert response.getheader("Cache-Control") == "no-store"
    assert response.getheader("Content-Type", "").startswith("application/json")
