"""Owner-addressed connectors: direct, host-bound transport without proxy or redirect delegation."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import threading
from collections.abc import Callable
from queue import Empty, Queue
from time import monotonic
from urllib.parse import SplitResult, urlsplit

_PRIVATE_RANGES = tuple(
    ipaddress.ip_network(value)
    for value in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "fc00::/7",
    )
)
MAX_REPLY_BYTES = 1_000_000
LARGE_TIMEOUT = 60  # seconds for one mail with its attachments, asked for by its caller
MAX_DNS_RESULTS = 32
REDIRECT_OR_ERROR = 300
TIMEOUT = 15.0
_DNS_SLOTS = threading.BoundedSemaphore(4)
_HTTP_METHODS = frozenset({"GET", "POST"})


def _private_ip(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return parsed.is_loopback or any(parsed in network for network in _PRIVATE_RANGES)


def _private(host: str) -> bool:
    return host == "localhost" or host.endswith((".local", ".ts.net")) or _private_ip(host)


def loopback_host(host: str) -> bool:
    """True for this computer's own names only: localhost, 127.0.0.1, ::1 (and the rest of 127/8 and ::1)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _parts(url: str) -> SplitResult:
    parts = urlsplit(url)
    if (
        not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
        or not (parts.scheme == "https" or (parts.scheme == "http" and _private(parts.hostname)))
    ):
        raise OSError("address_not_permitted")
    _ = parts.port  # Reject malformed ports before any lookup or connection.
    return parts


def permitted(url: str) -> bool:
    """Report whether a URL is permitted for the connector transport."""
    try:
        _parts(url)
    except (OSError, ValueError):
        return False
    return True


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise OSError("connector_timeout")
    return remaining


def _dns(host: str, deadline: float) -> list[str]:
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    if not _DNS_SLOTS.acquire(blocking=False):
        raise OSError("connector_resolver_busy")
    result: Queue[list[str]] = Queue(maxsize=1)

    def look_up() -> None:
        try:
            rows = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            result.put(list(dict.fromkeys(str(row[4][0]) for row in rows)))
        except (OSError, ValueError):
            result.put([])
        finally:
            _DNS_SLOTS.release()

    try:
        threading.Thread(target=look_up, daemon=True).start()
    except RuntimeError:
        _DNS_SLOTS.release()
        raise OSError("connector_resolver_unavailable") from None
    try:
        addresses = result.get(timeout=_remaining(deadline))
    except Empty:
        raise OSError("connector_timeout") from None
    if not addresses or len(addresses) > MAX_DNS_RESULTS:
        raise OSError("connector_unreachable")
    return addresses


class _DirectConnection(http.client.HTTPConnection):
    """Dial only the already-checked address; TLS, when used, verifies the named origin."""

    def __init__(self, host: str, port: int, address: str, *, secure: bool, deadline: float) -> None:
        super().__init__(host, port, timeout=_remaining(deadline))
        self._address, self._secure, self._deadline = address, secure, deadline

    def connect(self) -> None:
        """Open the network connection to the connector address within the deadline."""
        raw = socket.create_connection((self._address, self.port), _remaining(self._deadline))
        try:
            if self._secure:
                raw.settimeout(_remaining(self._deadline))
                raw = ssl.create_default_context().wrap_socket(raw, server_hostname=self.host)
            self.sock = raw
        except BaseException:
            raw.close()
            raise


def _bounded_body(reply: http.client.HTTPResponse, wire: socket.socket, deadline: float, most: int | None = None) -> bytes:
    most = MAX_REPLY_BYTES if most is None else most
    declared = reply.length
    if declared is not None and declared > most:
        raise OSError("connector_reply_too_large")
    result = bytearray()
    while not reply.isclosed():
        # A Connection: close response owns the last socket reference once the headers arrive.
        # Reading the final framed bytes closes that reference, so never re-arm a finished reply.
        wire.settimeout(_remaining(deadline))
        chunk = reply.read1(min(65_536, most + 1 - len(result)))
        if not chunk:
            break
        result.extend(chunk)
        if len(result) > most:
            raise OSError("connector_reply_too_large")
    if declared is not None and len(result) != declared:
        raise OSError("connector_reply_incomplete")
    return bytes(result)


def _public_destination(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.is_global and not (ip.is_multicast or ip.is_loopback or ip.is_link_local or ip.is_reserved)


def _checked_addresses(host: str, secure: bool, headers: dict[str, str], require_public: bool, deadline: float) -> list[str]:
    """Resolve the host and refuse any destination this request may not reach: a bearer token over plain http, a non-public address, a plain-http
    address that is not private, or a localhost name that resolves outside loopback."""
    if not secure and not loopback_host(host) and any(k.lower() == "authorization" for k in headers):
        raise OSError(
            "address_not_permitted"
        )  # a bearer token never travels over plain http, even to a private address; only this computer's own loopback may take it
    addresses = _dns(host, deadline)
    if require_public and (not secure or not all(_public_destination(address) for address in addresses)):
        raise OSError("address_not_permitted")
    if not secure and not all(_private_ip(address) for address in addresses):
        raise OSError("address_not_permitted")
    if host == "localhost" and not all(ipaddress.ip_address(address).is_loopback for address in addresses):
        raise OSError("address_not_permitted")
    return addresses


def _exchange(  # noqa: PLR0913 - one request, each part named
    conn: _DirectConnection,
    method: str,
    target: str,
    body: bytes | None,
    headers: dict[str, str],
    before_send: Callable[[], bool] | None,
    deadline: float,
    most: int | None = None,
    take: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """Connect, send the request once the owner's access check passes, and read a bounded reply before the deadline."""
    conn.connect()
    wire = conn.sock
    if not (wire is not None):
        raise RuntimeError("invariant violated")
    wire.settimeout(_remaining(deadline))
    if before_send is not None and not before_send():
        raise OSError("connector_access_ended")
    conn.request(method, target, body=body, headers=headers)
    wire.settimeout(_remaining(deadline))
    with conn.getresponse() as reply:
        _remaining(deadline)
        for name in take or ():
            take[name] = reply.getheader(name) or ""  # type: ignore[index]
        if reply.status >= REDIRECT_OR_ERROR:
            return reply.status, b""
        return reply.status, _bounded_body(reply, wire, deadline, most)


def request(  # noqa: PLR0913 - one request, each part named
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    *,
    require_public: bool = False,
    before_send: Callable[[], bool] | None = None,
    most: int | None = None,
    take: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """Return a direct bounded HTTP(S) response, never following redirects or ambient proxy settings. `take` names the reply headers to fill in."""
    if method not in _HTTP_METHODS:
        raise OSError("method_not_permitted")
    deadline = monotonic() + (TIMEOUT if most is None or most <= MAX_REPLY_BYTES else LARGE_TIMEOUT)
    try:
        parts = _parts(url)
        host = parts.hostname
        if not (host is not None):
            raise RuntimeError("invariant violated")
        secure = parts.scheme == "https"
        addresses = _checked_addresses(host, secure, headers, require_public, deadline)
        target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        conn = _DirectConnection(host, parts.port or (443 if secure else 80), addresses[0], secure=secure, deadline=deadline)
        try:
            return _exchange(conn, method, target, body, headers, before_send, deadline, most, take)
        finally:
            conn.close()
    except (http.client.HTTPException, ValueError) as error:
        raise OSError("connector_unreachable") from error
