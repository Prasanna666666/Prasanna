from __future__ import annotations

import json
from http import HTTPStatus

from atlas.registry import Module
from atlas.upstream import Upstreams


def test_gmail_history_is_added_to_the_documents_dashboard_card(monkeypatch):
    module = Module(
        id="documents",
        name="Documents",
        upstream="http://host.docker.internal:8502",
        highlights="/api/highlights?app=documents",
    )
    upstreams = Upstreams({"documents": module})
    calls = []

    def fake_authed(target, method, path, timeout):
        calls.append(path)
        if path == module.highlights:
            return HTTPStatus.OK, json.dumps(
                {"headline": "20 files", "sub": "local files", "items": [], "images": [], "link": "#/"}
            ).encode()
        if path == "/api/gmail/updates":
            return HTTPStatus.OK, json.dumps(
                {
                    "connected": True,
                    "messages": [{"subject": "Invoice", "from": "sender@example.com"}],
                    "new_messages": 1,
                    "error": None,
                }
            ).encode()
        raise AssertionError(path)

    monkeypatch.setattr(upstreams, "_authed", fake_authed)
    monkeypatch.setattr(upstreams, "health", lambda: {})
    result = upstreams.home()

    assert calls == [module.highlights, "/api/gmail/updates"]
    assert result["complete"] is True
    assert result["cards"]["documents"]["items"][0] == {
        "label": "Invoice",
        "value": "sender@example.com",
        "kind": "mail",
    }
    assert result["cards"]["documents"]["mail"]["new_messages"] == 1


def test_gmail_refresh_failure_marks_dashboard_incomplete(monkeypatch):
    module = Module(
        id="documents",
        name="Documents",
        upstream="http://host.docker.internal:8502",
        highlights="/api/highlights?app=documents",
    )
    upstreams = Upstreams({"documents": module})

    def fake_authed(target, method, path, timeout):
        if path == module.highlights:
            return HTTPStatus.OK, b'{"headline":"20 files","items":[],"images":[]}'
        raise OSError("unavailable")

    monkeypatch.setattr(upstreams, "_authed", fake_authed)
    monkeypatch.setattr(upstreams, "health", lambda: {})
    result = upstreams.home()

    assert result["complete"] is False
    assert "gmail" in result["errors"]
    assert result["refreshed_at"] is None
