"""The shared loopback bridge handler: a bearer token is checked on every request, and a malformed token is a refusal, never a crash."""

from __future__ import annotations

from atlas_core.loopback_bridge import handler_for


def _handler(token: str = "secret-token"):
    Handler = handler_for(lambda: token, {"/status": lambda _query: (200, {"ok": True})})
    handler = Handler.__new__(Handler)
    sent: list[int] = []
    handler._send = lambda status, data: sent.append(status)  # the transport is not under test
    return handler, sent


def _request(headers: dict[str, str]) -> list[int]:
    handler, sent = _handler()
    handler.headers = headers
    handler.path = "/status"
    handler.do_GET()
    return sent


def test_a_non_ascii_bearer_token_is_refused_with_401_not_an_exception():
    # http.server decodes header bytes as latin-1, so a non-ASCII value reaches the comparison as str.
    assert _request({"Authorization": "Bearer caf\u00e9"}) == [401]


def test_the_correct_token_is_accepted_and_a_wrong_one_is_refused():
    assert _request({"Authorization": "Bearer secret-token"}) == [200]
    assert _request({"Authorization": "Bearer wrong-token"}) == [401]
    assert _request({}) == [401]
