"""The shared request boundary: an unexpected error answers with a generic message and logs the detail locally. Synthetic data only."""

from __future__ import annotations

from http import HTTPStatus

from kit import http


class _State:
    def connect(self):
        return _Conn()


class _Conn:
    def close(self):
        pass


class _Service(http.ModuleHandler):
    state = _State()


def test_an_unexpected_error_returns_a_generic_500_and_logs_type_and_place_not_the_message(monkeypatch):
    events: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(http.log, "failed", lambda name, exc, **fields: events.append((name, str(exc), fields)))
    handler = _Service.__new__(_Service)
    sent: list[tuple[int, str]] = []
    handler._fail = lambda status, message: sent.append((status, message))

    def broken(state, conn):
        raise ValueError("synthetic detail /private/synthetic/path.py")

    handler._run({"/x": broken}, "/x")
    assert len(sent) == 1
    status, message = sent[0]
    assert status == HTTPStatus.INTERNAL_SERVER_ERROR
    assert "ValueError" not in message and "synthetic" not in message and ".py" not in message and "(in " not in message
    name, _, fields = events[0]
    assert name == "request failed" and fields["path"] == "/x"
    assert "detail" not in fields  # the message can quote private text, so the log never holds it
