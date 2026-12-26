"""Defensive transport checks on injected DNS/connection fixtures. No network calls."""

from __future__ import annotations

import io

import pytest

from atlas_core import connector_transport as transport


class Wire:
    def __init__(self, raw):
        self.raw = raw
        self.requests = []

    def makefile(self, *_args, **_kwargs):
        return io.BytesIO(self.raw)

    def sendall(self, data):
        self.requests.append(data)

    def settimeout(self, _delay):
        pass

    def close(self):
        pass


def test_local_provider_connection_pins_the_checked_address_and_ignores_proxy_environment(monkeypatch):
    monkeypatch.setenv("http_proxy", "http://unused.invalid/")
    monkeypatch.setattr(transport, "_dns", lambda _host, _deadline: ["192.168.0.41"])
    wire = Wire(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
    seen = []

    def connect(target, timeout):
        seen.append(target)
        return wire

    monkeypatch.setattr(transport.socket, "create_connection", connect)
    assert transport.request("GET", "http://bridge.local:8080/atlas/v1/ping", {"Authorization": "Bearer sample"}, None) == (200, b"{}")
    assert seen == [("192.168.0.41", 8080)]
    sent = b"".join(wire.requests)
    assert b"GET /atlas/v1/ping HTTP/1.1" in sent and b"Host: bridge.local:8080" in sent


def test_plain_bridge_requires_all_addresses_to_be_private_before_connect(monkeypatch):
    monkeypatch.setattr(transport, "_dns", lambda _host, _deadline: ["192.168.0.41", "93.184.216.34"])

    def should_not_dial(*_args):
        pytest.fail("The connector should refuse before opening any connection")

    monkeypatch.setattr(transport.socket, "create_connection", should_not_dial)
    with pytest.raises(OSError, match="address_not_permitted"):
        transport.request("GET", "http://bridge.local/atlas/v1/ping", {}, None)
    assert not transport.permitted("https://name:password@example.invalid/")
    assert transport.permitted("http://[::1]:6080/")


def test_provider_redirect_is_only_a_status_and_body_caps_never_return_truncated_data(monkeypatch):
    monkeypatch.setattr(transport, "_dns", lambda _host, _deadline: ["10.1.1.5"])
    redirect = Wire(b"HTTP/1.1 302 Found\r\nLocation: https://different.invalid/\r\nContent-Length: 0\r\n\r\n")
    large = Wire(b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\nabcdefg")
    pool = iter([redirect, large])
    monkeypatch.setattr(transport.socket, "create_connection", lambda *_args: next(pool))
    assert transport.request("GET", "http://bridge.local/feed", {}, None) == (302, b"")
    monkeypatch.setattr(transport, "MAX_REPLY_BYTES", 6)
    with pytest.raises(OSError, match="connector_reply_too_large"):
        transport.request("GET", "http://bridge.local/feed", {}, None)


@pytest.mark.parametrize(
    ("framing", "expected"),
    [
        (b"Content-Length: 2\r\n", (200, b"{}")),
        (b"Content-Length: 4\r\n", "connector_reply_incomplete"),
        (b"", (200, b"{}")),
    ],
)
def test_close_delimited_connector_reply_verifies_completion_without_touching_a_closed_socket(monkeypatch, framing, expected):
    class ClosingWire(Wire):
        def settimeout(self, _delay):
            if getattr(self, "file", None) is not None and self.file.closed:
                raise OSError("socket already closed")

        def makefile(self, *args, **kwargs):
            self.file = super().makefile(*args, **kwargs)
            return self.file

    wire = ClosingWire(b"HTTP/1.0 200 OK\r\nConnection: close\r\n" + framing + b"\r\n{}")
    monkeypatch.setattr(transport.socket, "create_connection", lambda *_args: wire)
    url = "http://127.0.0.1:8080/atlas/v1/ping"
    if isinstance(expected, str):
        with pytest.raises(OSError, match=expected):
            transport.request("GET", url, {}, None)
    else:
        assert transport.request("GET", url, {}, None) == expected
