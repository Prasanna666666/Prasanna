"""The remote channel, opt-in and narrow (Stage 8, decision G-O14): a relay that lets a paired phone reach the Core over a PRIVATE network, and nothing else.

The Core still serves only its owner-only Unix socket. This module is a separate, optional listener (started only by `--relay-bind`) that forwards complete HTTP requests to that socket and the reply back. It adds
no authority: every request must carry the device's own signature, which the Core checks, so the relay holds no key and no secret.

* **Never a public port.** It binds only a literal loopback, private-range, link-local or shared-address (VPN, for example Tailscale's 100.64.0.0/10) IPv4 address. A wildcard address, a name, a public address
  or anything it cannot classify is refused before a socket is opened.
* **Only the contract.** Only `/v1/` paths are forwarded, never the first-owner enrolment (`/v1/enrol`, which is local to the Core). A malformed, chunked, oversized or slow request is refused or dropped.
* **Bounded.** A fixed number of simultaneous connections, a deadline for each, a cap on the head and on the body, one request per connection.
* **Confidentiality.** Every listener that is not on loopback must be TLS (1.2 or later; the owner's certificate and key, or else one Atlas makes for that address, pinned by the pairing invite); a private or VPN address without TLS is refused, because signed requests and replies carry health and finance data. Loopback stays plain for the Mac's own clients. TLS configuration failures never start a plain listener in its place.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
import socketserver
import ssl
import stat
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .identity import write_durably

MAX_BODY_BYTES = 64 * 1024  # the API's own cap (a test keeps them equal)
MAX_HEAD_BYTES = 16 * 1024
MAX_RESPONSE_BYTES = 4_000_000  # what a phone accepts (AtlasKit HTTPTransport.maxReply is the same number); the relay never forwards more
MAX_CONNECTIONS = 32
DEADLINE = 60.0
_PRIVATE_RANGES = tuple(
    ipaddress.ip_network(value)
    for value in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
    )
)
_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.\^_`|~-]+\Z")
_ALLOWED_METHODS = frozenset({"GET", "POST"})
_ALLOWED_PROTOCOLS = frozenset({"HTTP/1.0", "HTTP/1.1"})
LOCAL_ONLY_PATHS = frozenset({"/v1/enrol", "/v1/chat/plan", "/v1/ask/offline-sample", "/v1/goals/preview"})
REQUEST_LINE_PARTS = 3
_TLS_HANDSHAKE_SECONDS = 10.0
_TLS_FILE_LIMIT = 1024 * 1024
_TLS_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class RelayRefused(Exception):
    """The relay was asked to do something it will not. Carries a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _tls_material(path: Path, *, private: bool) -> bytes:
    with os.fdopen(os.open(path, _TLS_FLAGS), "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or not 1 <= before.st_size <= _TLS_FILE_LIMIT
            or before.st_uid != os.getuid()
            or before.st_mode & (0o077 if private else 0o022)
        ):
            raise RelayRefused("invalid_tls_material")
        content = stream.read(_TLS_FILE_LIMIT + 1)
        after = os.fstat(stream.fileno())
        if len(content) != before.st_size or (before.st_mtime_ns, before.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns):
            raise RelayRefused("invalid_tls_material")
        return content


def relay_tls(certificate: Path, key: Path) -> ssl.SSLContext:
    """Load exact owner-provided files without prompting for passwords or emitting path/key details."""
    try:
        cert_pem, key_pem = _tls_material(certificate, private=False), _tls_material(key, private=True)
        with tempfile.TemporaryDirectory(prefix="atlas-relay-tls-") as work:
            snapshot = Path(work)
            cert_copy, key_copy = snapshot / "certificate", snapshot / "key"
            for path, data in ((cert_copy, cert_pem), (key_copy, key_pem)):
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
                with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
                    stream.write(data)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.set_alpn_protocols(["http/1.1"])
            context.load_cert_chain(cert_copy, key_copy, password=lambda: b"")
            return context
    except (OSError, ValueError):
        raise RelayRefused("invalid_tls_material") from None


_CERTIFICATE_DAYS = 820  # within the 825 days Apple platforms accept for a TLS server certificate
_CERTIFICATE_RENEW = timedelta(days=30)


def _reusable(certificate: Path, key: Path, address: ipaddress.IPv4Address) -> str | None:
    try:
        cert = x509.load_pem_x509_certificate(_tls_material(certificate, private=False))
        _tls_material(key, private=True)
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)
        if address in names and cert.not_valid_after_utc - _CERTIFICATE_RENEW > datetime.now(UTC):
            return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    except (RelayRefused, OSError, ValueError, x509.ExtensionNotFound):
        pass
    return None


def own_certificate(folder: Path, host: str) -> tuple[Path, Path, str]:
    """Atlas's own TLS certificate for the relay's private address: (certificate file, key file, SHA-256 of the certificate). Kept in the Core's folder
    with mode 0600 and reused until it is close to expiry or the address changes. A device trusts it only through the digest pinned from the pairing invite."""
    address = ipaddress.IPv4Address(host)
    certificate, key = folder / "relay-certificate.pem", folder / "relay-key.pem"
    if (digest := _reusable(certificate, key, address)) is not None:
        return certificate, key, digest
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Atlas private relay")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=_CERTIFICATE_DAYS))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(private, hashes.SHA256())
    )
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    write_durably(key, pem.decode("ascii"))
    write_durably(certificate, cert.public_bytes(serialization.Encoding.PEM).decode("ascii"))
    return certificate, key, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def permitted_bind(host: str) -> bool:
    """True only for a literal IPv4 address that is loopback, private, link-local or in the shared (VPN) range. Never a wildcard, a name or a public address."""
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    if address.is_unspecified or address.is_multicast or address.is_reserved:
        return False
    return address.is_loopback or address.is_link_local or any(address in network for network in _PRIVATE_RANGES)


def _refusal(status: int, text: str) -> bytes:
    body = b'{"code":"invalid_request"}'
    return f"HTTP/1.1 {status} {text}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body


def _read_head(conn: socket.socket, deadline: float) -> tuple[bytes, bytes] | None:
    data = b""
    while b"\r\n\r\n" not in data:
        if len(data) > MAX_HEAD_BYTES or time.monotonic() > deadline:
            return None
        chunk = conn.recv(4096)
        if not chunk:
            return None
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    return None if len(head) > MAX_HEAD_BYTES else (head, rest)


def _check_target(target: str) -> None:
    """Refuse a request target that is local-only, ambiguous or not forwardable to Core."""
    path = target.split("?", 1)[0]
    decoded = unquote(path)
    if (
        not target.startswith("/v1/")
        or decoded in LOCAL_ONLY_PATHS
        or decoded.startswith(("/v1/provider-mail/", "/v1/picked-text/"))
        or ".." in decoded.split("/")
        or "#" in target
        or "\\" in decoded
        or not target.isascii()
        or any(ch.isspace() for ch in target)
    ):
        raise RelayRefused("path_not_forwarded")


def _parse_headers(lines: list[str]) -> dict[str, str] | None:
    """Header map by lower-case name, or None when a header line is malformed or repeated."""
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        key = name.lower()
        if not sep or not _HEADER_NAME.fullmatch(name) or key in headers:
            return None
        headers[key] = value.strip()
    return headers


def _declared(head: bytes) -> int | None:
    """Refuse ambiguous framing before passing one signed, bounded request to Core."""
    lines = head.decode("latin-1").split("\r\n")
    if any(ord(c) < 32 and c != "\t" for line in lines for c in line):
        return None  # a bare CR or LF would be read by Core as a second line, smuggling a request past the path filter
    parts = lines[0].split(" ")
    if len(parts) != REQUEST_LINE_PARTS or parts[0] not in _ALLOWED_METHODS or parts[2] not in _ALLOWED_PROTOCOLS:
        return None
    _check_target(parts[1])
    headers = _parse_headers(lines)
    if headers is None:
        return None
    length = headers.get("content-length", "0")
    if "transfer-encoding" in headers or not length.isascii() or not length.isdigit() or len(length) > len(str(MAX_BODY_BYTES)):
        return None
    declared = int(length)
    return declared if declared <= MAX_BODY_BYTES else None


def _reply_complete(reply: bytes) -> bool:
    """True once a reply has its head and the body its Content-Length declares (the upstream may keep the connection open)."""
    head, sep, body = reply.partition(b"\r\n\r\n")
    if not sep:
        return False
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length" and value.strip().isdigit():
            return len(body) >= int(value.strip())
    return False


def _read_request(conn: socket.socket, deadline: float) -> bytes | None:
    """One complete request (head and declared body), or None if it is malformed, too large or too slow."""
    first = _read_head(conn, deadline)
    if first is None:
        return None
    head, body = first
    length = _declared(head)
    if length is None or len(body) > length:
        return None
    while len(body) < length:
        chunk = conn.recv(min(65536, length - len(body))) if time.monotonic() <= deadline else b""
        if not chunk:
            return None
        body += chunk
    return head + b"\r\n\r\n" + body[:length]


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        """Handle one relay connection within its deadline, reading the request and writing the response."""
        server: Relay = self.server  # type: ignore[assignment]
        deadline = time.monotonic() + DEADLINE
        self.request.settimeout(_TLS_HANDSHAKE_SECONDS)
        try:
            if server.tls is None:
                self._serve(self.request, server.socket_path, deadline)
            else:
                with server.tls.wrap_socket(self.request, server_side=True) as channel:
                    self._serve(channel, server.socket_path, deadline)
        except (OSError, UnicodeDecodeError):
            return  # broken handshakes or requests are closed without sending plaintext

    def _serve(self, channel: socket.socket, socket_path: Path, deadline: float) -> None:
        try:
            request = _read_request(channel, deadline)
        except RelayRefused:
            channel.sendall(_refusal(403, "Forbidden"))
            return
        if request is None:
            channel.sendall(_refusal(400, "Bad Request"))
            return
        self._forward(channel, request, socket_path, deadline)

    def _forward(self, channel: socket.socket, request: bytes, socket_path: Path, deadline: float) -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
            upstream.settimeout(30.0)
            try:
                reached = upstream.connect_ex(str(socket_path)) == 0
            except OSError:  # a socket path longer than the system allows
                reached = False
            if not reached:
                channel.sendall(_refusal(502, "Bad Gateway"))
                return
            upstream.sendall(request)
            reply = bytearray()
            finished = False
            while time.monotonic() < deadline and len(reply) <= MAX_RESPONSE_BYTES:
                chunk = upstream.recv(65536)
                if not chunk:
                    finished = True
                    break
                reply += chunk
                if _reply_complete(bytes(reply)):
                    finished = True
                    break
        # The whole reply is checked before anything is sent: a reply over the cap, or one cut short by the deadline, is refused in full
        # (502 or 504), never forwarded as a silently cut response.
        if len(reply) > MAX_RESPONSE_BYTES:
            channel.sendall(_refusal(502, "Bad Gateway"))
        elif not finished:
            channel.sendall(_refusal(504, "Gateway Timeout"))
        else:
            channel.sendall(bytes(reply))


_ServerRequest = socket.socket | tuple[bytes, socket.socket]


class Relay(socketserver.ThreadingTCPServer):
    """A threaded TCP relay server that serves each connection in its own daemon thread."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, host: str, port: int, socket_path: Path, *, tls: ssl.SSLContext | None = None) -> None:
        if not permitted_bind(host):
            raise RelayRefused("address_not_private")  # nothing is opened for an address that could be reached from the Internet
        if tls is None and not ipaddress.IPv4Address(host).is_loopback:
            raise RelayRefused("tls_required")  # a private or VPN address is never served in plaintext
        self.socket_path, self.tls = socket_path, tls
        self.pinned_sha256: str | None = None  # set when the listener uses Atlas's own certificate, which a device pins at pairing
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__((host, port), _Handler)

    def process_request(self, request: _ServerRequest, client_address: tuple[str, int]) -> None:
        # The base signature also covers datagram servers; this relay accepts only TCP sockets.
        """Accept a request socket for processing, ignoring anything that is not a socket."""
        if not isinstance(request, socket.socket):
            return
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request: _ServerRequest, client_address: tuple[str, int]) -> None:
        """Process one request in its own thread, delegating to the base server."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def start(self) -> threading.Thread:
        """Start serving requests on a daemon thread and return that thread."""
        thread = threading.Thread(target=self.serve_forever, daemon=True)
        thread.start()
        return thread

    def close(self) -> None:
        """Stop the relay server and close its listening socket."""
        self.shutdown()
        self.server_close()
