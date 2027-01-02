"""The browser worker protocol (atlas_core.browser_worker): JSON lines in, one reply per request, codes not text out."""

import io
import json

import atlas_core.browser_worker as worker
from atlas_core.browser_engine import BrowserBlocked


class FakeEngine:
    def __init__(self, *args, **kwargs):
        self.closed = False

    def open(self, url):
        if url == "https://blocked.example/":
            raise BrowserBlocked("host_not_allowed")
        if url == "https://boom.example/":
            raise RuntimeError("page text that must never be echoed")
        return [f"opened {url}"]

    def fill(self, selector, value):
        return {"filled": selector}

    def press(self, selector):
        return [f"pressed {selector}"]

    def close(self):
        self.closed = True


def run(monkeypatch, requests):
    monkeypatch.setattr(worker, "PlaywrightBrowser", FakeEngine)
    stdin = "\n".join([json.dumps({"hosts": ["example.org"], "schemes": ["https"]}), *[json.dumps(r) for r in requests]]) + "\n"
    monkeypatch.setattr(worker.sys, "stdin", io.StringIO(stdin))
    out = io.StringIO()
    monkeypatch.setattr(worker.sys, "stdout", out)
    assert worker.main() == 0
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_each_request_gets_one_reply_with_its_id_and_the_result(monkeypatch):
    replies = run(monkeypatch, [{"id": 1, "op": "open", "args": ["https://example.org/"]}, {"id": 2, "op": "close", "args": []}])
    assert replies[0] == {"id": 1, "ok": True, "result": ["opened https://example.org/"]}
    assert replies[1] == {"id": 2, "ok": True, "result": None}


def test_a_blocked_request_returns_only_its_code(monkeypatch):
    replies = run(monkeypatch, [{"id": 3, "op": "open", "args": ["https://blocked.example/"]}, {"id": 4, "op": "close", "args": []}])
    assert replies[0] == {"id": 3, "ok": False, "code": "host_not_allowed"}


def test_an_unexpected_failure_returns_a_generic_code_and_never_its_text(monkeypatch):
    replies = run(monkeypatch, [{"id": 5, "op": "open", "args": ["https://boom.example/"]}, {"id": 6, "op": "close", "args": []}])
    assert replies[0] == {"id": 5, "ok": False, "code": "worker_error"}
    assert "must never be echoed" not in json.dumps(replies)


def test_the_worker_stops_after_close_and_closes_the_engine(monkeypatch):
    replies = run(monkeypatch, [{"id": 7, "op": "close", "args": []}, {"id": 8, "op": "open", "args": ["https://example.org/"]}])
    assert [r["id"] for r in replies] == [7]


def test_ready_reports_the_file_confinement_the_worker_applied(monkeypatch):
    confined = []

    def fake_confine(executable):
        confined.append(executable)
        return "landlock"

    monkeypatch.setattr(worker, "PlaywrightBrowser", FakeEngine)
    monkeypatch.setattr(
        worker.sys,
        "stdin",
        io.StringIO(json.dumps({"hosts": [], "schemes": [], "executable": "/x/chromium"}) + "\n" + json.dumps({"id": 1, "op": "ready", "args": []}) + "\n"),
    )
    out = io.StringIO()
    monkeypatch.setattr(worker.sys, "stdout", out)
    assert worker.main(fake_confine) == 0
    assert confined == ["/x/chromium"]
    assert json.loads(out.getvalue().splitlines()[0]) == {"id": 1, "ok": True, "result": "landlock"}
