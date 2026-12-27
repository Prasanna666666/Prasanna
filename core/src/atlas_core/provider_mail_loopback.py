"""One fixed loopback receiver for explicit desktop OAuth. No Core API, outbound traffic, or browser data logging."""

from __future__ import annotations

import re
import secrets
import socket
from collections.abc import Callable
from time import monotonic
from urllib.parse import parse_qsl

HOST = "127.0.0.1"
PATH = "/atlas/mail/callback"
_MAX_HEADERS = 20_480
_MAX_TARGET = 16_000
_HEADER_VALUE_MIN = ord(" ")
_ASCII_DELETE = 0x7F
_TARGET_BYTES = range(ord("!"), _ASCII_DELETE)
_REQUEST_LINE_FIELDS = 3
_WAIT_SECONDS = 300.0
_PEER_SECONDS = 2.0
_POLL_SECONDS = 0.15
_HEADER_NAME = re.compile(rb"[A-Za-z0-9!#$%&'*+.^_`|~-]+")

_OK = b"Atlas received the sign-in response. Return to Atlas to see the result."
_BAD = b"Atlas did not accept this response. Return to Atlas to try again."


def _header_host(lines: list[bytes]) -> bytes:
    hosts: list[bytes] = []
    for line in lines:
        name, separator, value = line.partition(b":")
        if not separator or not _HEADER_NAME.fullmatch(name) or any(byte < _HEADER_VALUE_MIN or byte == _ASCII_DELETE for byte in value):
            return b""
        lower = name.lower()
        if lower == b"host":
            hosts.append(value.strip(b" "))
        elif lower in {b"transfer-encoding", b"expect", b"upgrade"} or (lower == b"content-length" and value.strip(b" ") != b"0"):
            return b""
    return hosts[0] if len(hosts) == 1 else b""


def _valid_query(query: str, state: str) -> bool:
    try:
        pairs = parse_qsl(query, keep_blank_values=True, max_num_fields=12, strict_parsing=True)
    except ValueError:
        return False
    values = dict(pairs)
    supplied = values.get("state", "")
    return (
        len(values) == len(pairs) and supplied.isascii() and secrets.compare_digest(supplied, state) and bool(values.get("code")) != bool(values.get("error"))
    )


def _callback(raw: bytes, authority: str, state: str) -> str | None:
    head, separator, rest = raw.partition(b"\r\n\r\n")
    if not separator or rest or len(head) > _MAX_HEADERS:
        return None
    first, *headers = head.split(b"\r\n")
    pieces = first.split(b" ")
    if len(pieces) != _REQUEST_LINE_FIELDS or pieces[0] != b"GET" or pieces[2] != b"HTTP/1.1":
        return None
    expected = authority.encode("ascii")
    target = pieces[1]
    if (
        len(target) > _MAX_TARGET
        or not target.startswith(PATH.encode("ascii") + b"?")
        or b"#" in target
        or any(byte not in _TARGET_BYTES for byte in target)
        or _header_host(headers) != expected
    ):
        return None
    decoded = target.decode("ascii")
    return "http://" + authority + decoded if _valid_query(decoded.partition("?")[2], state) else None


def _response(accepted: bool) -> bytes:
    status, body = (b"200 OK", _OK) if accepted else (b"400 Bad Request", _BAD)
    return (
        b"HTTP/1.1 " + status + b"\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8"
        b"\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff"
        b"\r\nContent-Security-Policy: default-src 'none'; frame-ancestors 'none'\r\nContent-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body
    )


class MailCallback:
    """Reserve a random IPv4 loopback port before creating the provider URL. Dispose after one owner-matched response."""

    def __init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._socket.bind((HOST, 0))
            self._socket.listen(3)
            self.port: int = self._socket.getsockname()[1]
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Close the loopback listening socket."""
        self._socket.close()

    def _read(self, client: socket.socket, deadline: float, current: Callable[[], bool]) -> bytes:
        data = bytearray()
        remaining = deadline - monotonic()
        while current() and remaining > 0 and len(data) < _MAX_HEADERS:
            client.settimeout(min(_POLL_SECONDS, remaining))
            try:
                block = client.recv(min(4096, _MAX_HEADERS - len(data)))
            except TimeoutError:
                block = None
            if block == b"":
                break
            if block:
                data.extend(block)
                if b"\r\n\r\n" in data:
                    return bytes(data)
            remaining = deadline - monotonic()
        return b""

    def _receive_peer(self, client: socket.socket, deadline: float, state: str, current: Callable[[], bool]) -> str | None:
        with client:
            try:
                raw = self._read(client, min(deadline, monotonic() + _PEER_SECONDS), current)
                result = _callback(raw, f"{HOST}:{self.port}", state) if current() and monotonic() < deadline else None
                client.settimeout(_POLL_SECONDS)
                client.sendall(_response(result is not None))
            except OSError:
                return None
            return result

    def receive(self, state: str, *, current: Callable[[], bool], seconds: float = _WAIT_SECONDS) -> str:
        """Return the callback only to its caller, not to the web page. The OAuth exchange revalidates it independently."""
        deadline = monotonic() + min(_WAIT_SECONDS, max(0.0, seconds))
        try:
            while current() and (remaining := deadline - monotonic()) > 0:
                self._socket.settimeout(min(_POLL_SECONDS, remaining))
                try:
                    client, addr = self._socket.accept()
                except TimeoutError:
                    continue
                if addr[0] != HOST:
                    client.close()
                    continue
                result = self._receive_peer(client, deadline, state, current)
                if result is not None and current() and monotonic() < deadline:
                    return result
        except OSError:
            pass
        finally:
            self.close()
        raise OSError("mail_sign_in_callback_unavailable")
