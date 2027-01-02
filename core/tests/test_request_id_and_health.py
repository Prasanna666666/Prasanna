"""Observability 3 and 5 (Core side). A client's X-Atlas-Request-Id is echoed back and logged on the api.request event when it is 1-64 characters of
[A-Za-z0-9._-]; anything else is replaced by a generated id. GET /v1/health (API 1.1) is unauthenticated and answers {"ok": true} only. Synthetic data only."""

from __future__ import annotations

import json
import re

from conftest import World, grant
from test_api import Harness

REPLY = "X-Atlas-Request-Id"
H_VERSION = "x-atlas-api-version"
GENERATED = re.compile(r"[0-9a-f]{32}")


def _harness(tmp_path) -> Harness:
    return Harness(World(tmp_path, [grant("documents")]))


def _api_events(h: Harness) -> list[dict]:
    return [json.loads(line) for line in h.w.lines if '"event":"api.request"' in line]


def test_a_valid_client_request_id_is_echoed_and_logged(tmp_path):
    h = _harness(tmp_path)
    sent = "req-abc.123_XYZ"
    r = h.call("GET", "/v1/version", headers={"x-atlas-request-id": sent})
    assert r.status == 200 and r.headers[REPLY] == sent
    assert any(e.get("request_id") == sent and e["status"] == 200 for e in _api_events(h))


def test_a_request_without_an_id_gets_a_generated_one_that_is_returned_and_logged(tmp_path):
    h = _harness(tmp_path)
    r = h.call("GET", "/v1/version")
    generated = r.headers[REPLY]
    assert GENERATED.fullmatch(generated)
    assert any(e.get("request_id") == generated for e in _api_events(h))


def test_an_invalid_client_request_id_is_replaced_never_echoed(tmp_path):
    h = _harness(tmp_path)
    for bad in ["has space", "x" * 65, "semi;colon", "é-unicode", ""]:
        r = h.call("GET", "/v1/version", headers={"x-atlas-request-id": bad})
        assert r.headers[REPLY] != bad and GENERATED.fullmatch(r.headers[REPLY]), bad
    r = h.call("GET", "/v1/version", headers={"x-atlas-request-id": "y" * 64})
    assert r.headers[REPLY] == "y" * 64  # the 64-character limit itself is accepted


def test_a_failed_request_still_returns_and_logs_its_request_id(tmp_path):
    h = _harness(tmp_path)
    r = h.call("GET", "/v1/tasks/aaaaaaaa", headers={"x-atlas-request-id": "trace-0001"}, version="1.0", sign=False)
    assert r.status == 401 and r.headers[REPLY] == "trace-0001"
    assert any(e.get("request_id") == "trace-0001" for e in _api_events(h))


def test_liveness_answers_ok_only_without_any_identity(tmp_path):
    h = _harness(tmp_path)
    r = h.call("GET", "/v1/health", headers={H_VERSION: "1.1"}, sign=False)
    assert r.status == 200
    assert json.loads(r.body) == {"ok": True}
    assert r.headers["Cache-Control"] == "no-store"


def test_liveness_is_1_1_only_and_refuses_other_methods(tmp_path):
    h = _harness(tmp_path)
    assert h.call("GET", "/v1/health", sign=False).status == 401  # no version header: not a liveness probe
    assert h.call("POST", "/v1/health", {}, headers={H_VERSION: "1.1"}, sign=False).status != 200
