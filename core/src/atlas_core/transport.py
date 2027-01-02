"""Local transport: HTTP over a Unix domain socket in an owner-only folder, with the peer's user id checked on every connection.

This is the local seam only. A remote iOS transport is a separate, gated design (G-O14); it would reuse the same signed requests.
Linux (SO_PEERCRED) is exercised by the CI test suites. macOS (LOCAL_PEERCRED) has no CI runner since the Mac app was dropped (20 Dec 2026).
"""

from __future__ import annotations

import errno
import os
import socket
import socketserver
import stat
import struct
import sys
import threading
import time
from collections.abc import Iterable
from email.message import Message
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from .api import MAX_BODY_BYTES, CoreApi, Request, Response, framing_error

SOL_LOCAL, LOCAL_PEERCRED = 0, 0x001  # macOS
XUCRED_FORMAT = "=II"  # cr_version, cr_uid (the groups that follow are not needed)
XUCRED_SIZE = 76
SOCKET_MODE, DIR_MODE = 0o600, 0o700
READ_TIMEOUT = 15.0  # seconds a client may stay silent while sending its request; the stream of a long answer is not affected (the server only writes there)
MAX_LENGTH_DIGITS = len(str(MAX_BODY_BYTES))  # a longer number cannot be within the cap (and is never converted, so a huge one cannot raise)
MAX_CONNECTIONS = 64  # simultaneous connections served; one owner, so this is generous, and the rest are closed unserved


class PrivateSocketUnavailable(OSError):
    """The Core couldn't safely bind the private local socket."""


def peer_uid(sock: socket.socket) -> int | None:
    """The user id of the process on the other end, or None if the platform cannot say."""
    if sys.platform.startswith("linux"):
        _pid, uid, _gid = struct.unpack("=iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("=iII")))
        return int(uid)
    if sys.platform == "darwin":
        raw = sock.getsockopt(SOL_LOCAL, LOCAL_PEERCRED, XUCRED_SIZE)
        return int(struct.unpack(XUCRED_FORMAT, raw[: struct.calcsize(XUCRED_FORMAT)])[1])
    return None


def declared_length(headers: Message) -> int | None:
    """The body length the client declared, or None if the framing is not one this transport accepts: chunked or any other transfer coding, a missing-or-repeated
    or non-decimal Content-Length, a negative one, or one above the API's cap. Judged from the headers alone, before a single body byte is read."""
    if headers.get_all("transfer-encoding") is not None:
        return None
    values = headers.get_all("content-length") or ["0"]
    if len(values) != 1:
        return None
    text = values[0].strip()
    if (
        not (text.isascii() and text.isdigit()) or len(text) > MAX_LENGTH_DIGITS
    ):  # ASCII digits only (int() also takes signs, spaces, underscores and other scripts)
        return None
    length = int(text)
    return length if length <= MAX_BODY_BYTES else None


class LocalHandler(BaseHTTPRequestHandler):
    """One connection: peer check, request framing, the API call, the reply. The API, the allowed users and the read timeout are set by `make_handler`."""

    protocol_version = "HTTP/1.1"
    api: CoreApi
    allowed: frozenset[int] = frozenset()

    def setup(self) -> None:
        """Set up the connection and record whether the peer's user identifier is allowed."""
        super().setup()
        uid = peer_uid(self.request)
        self._peer_ok = uid is not None and uid in self.allowed

    def log_message(self, format: str, *args: object) -> None:
        """Ignore request log messages so that they are not written out."""
        return

    def _serve(self) -> None:
        if not self._peer_ok:
            self.send_response(403)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        length = declared_length(self.headers)
        if length is None or len(self.headers.get_all("x-atlas-api-version") or []) > 1:  # a repeated version header is never guessed at
            self._refuse()
            return
        body = self._read_body(length)
        if body is None:
            self.close_connection = True  # the client stopped sending, or closed early, before the declared body arrived
            return
        response = self.api.handle(Request(self.command, self.path, dict(self.headers.items()), body))
        self._reply(response)

    def _read_body(self, length: int) -> bytes | None:
        try:
            body = self.rfile.read(length) if length else b""
        except OSError:  # includes the read timeout
            return None
        return body if len(body) == length else None

    def _reply(self, response: Response) -> None:
        response = response.for_delivery()
        self.send_response(response.status)
        for key, value in response.headers.items():
            self.send_header(key, value)
        if response.stream is None:
            self.send_header("content-length", str(len(response.body)))
            self.end_headers()
            self.wfile.write(response.body)
            return
        self.send_header("connection", "close")
        self.end_headers()
        try:
            for chunk in response.stream:
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):  # the client left mid-stream: nothing more to send, and not an error to report
            pass
        self.close_connection = True

    def _refuse(self) -> None:
        """Bad framing: a fixed client error, then the connection is closed (an unread body would otherwise be mistaken for the next request)."""
        response = framing_error()
        self.send_response(response.status)
        for key, value in response.headers.items():
            self.send_header(key, value)
        self.send_header("content-length", str(len(response.body)))
        self.send_header("connection", "close")
        self.end_headers()
        self.wfile.write(response.body)
        self.close_connection = True

    do_GET = do_POST = do_DELETE = _serve  # DELETE is used only by the 1.1 consent route; the API refuses it everywhere else


def make_handler(api: CoreApi, allowed_uids: Iterable[int], read_timeout: float = READ_TIMEOUT) -> type[BaseHTTPRequestHandler]:
    """Build the request handler class for the API, allowing only the given user identifiers and the read timeout."""

    class Handler(LocalHandler):
        timeout = read_timeout  # a client that stops sending (headers or declared body) is dropped instead of holding a thread forever

    Handler.api, Handler.allowed = api, frozenset(allowed_uids)
    return Handler


Connection = socket.socket | tuple[bytes, socket.socket]


MAX_SOCKET_PATH = 103 if sys.platform == "darwin" else 107  # sun_path is 104 bytes on macOS and 108 on Linux, including the terminating NUL


class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """A threaded server listening on a Unix socket, with a limit on concurrent requests."""

    daemon_threads = True

    def __init__(self, path: str, handler: type[BaseHTTPRequestHandler], max_connections: int = MAX_CONNECTIONS) -> None:
        self._slots = threading.BoundedSemaphore(max_connections)
        self._busy = 0
        self._idle = threading.Condition()
        super().__init__(path, handler)

    def process_request(self, request: Connection, client_address: object) -> None:
        """Accept a request only if a concurrency slot is free, otherwise refuse it."""
        if not self._slots.acquire(blocking=False):  # every slot busy: refuse by closing, without reading or replying (bounds threads and memory)
            self.shutdown_request(request)
            return
        with self._idle:
            self._busy += (
                1  # admitted work is counted BEFORE its thread starts, so a drain can never see an empty count while an accepted handler is still being spawned
            )
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._finished()
            raise

    def process_request_thread(self, request: Connection, client_address: object) -> None:
        """Process one request in its own thread, releasing its concurrency slot afterwards."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._finished()

    def _finished(self) -> None:
        self._slots.release()
        with self._idle:
            self._busy -= 1
            self._idle.notify_all()

    def drain(self, timeout: float) -> bool:
        """Wait until every request being served has finished (call after `shutdown()`, which stops new ones). True if none is left; False if the deadline passed with work still running."""
        deadline = time.monotonic() + timeout
        with self._idle:
            while self._busy:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._idle.wait(left)
        return True


def _answers(path: Path) -> bool:
    """True if something is listening on this Unix socket path right now."""
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(2)
        code = probe.connect_ex(str(path))
        if code == 0:
            return True
        if code in {errno.ECONNREFUSED, errno.ENOENT, errno.ENOTSOCK}:
            return False
        raise OSError(code, "the Core socket could not be checked safely")
    finally:
        probe.close()


def _owned_socket_node(info: os.stat_result) -> bool:
    return stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()


def serve_unix(
    path: str | Path,
    api: CoreApi,
    allowed_uids: Iterable[int] | None = None,
    *,
    max_connections: int = MAX_CONNECTIONS,
    read_timeout: float = READ_TIMEOUT,
) -> UnixServer:
    """Bind the socket (owner-only, in an owner-only folder) and return the server; the caller runs serve_forever()."""
    sock_path = Path(path)
    if len(os.fsencode(sock_path)) > MAX_SOCKET_PATH:
        raise OSError(
            f"The Core socket path is {len(os.fsencode(sock_path))} bytes; a Unix socket path may be at most {MAX_SOCKET_PATH} on this system. Use a shorter data folder."
        )
    sock_path.parent.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
    fd = os.open(sock_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise OSError("the Core socket directory must be owned by this user")
        os.fchmod(fd, DIR_MODE)
    finally:
        os.close(fd)
    if os.path.lexists(sock_path):
        existing = sock_path.lstat()
        if stat.S_ISLNK(existing.st_mode):
            raise OSError("the Core socket must not be a symbolic link")
        if not _owned_socket_node(existing):
            raise OSError("the existing path is not a socket owned by this user; it was left unchanged")
        if _answers(sock_path):
            raise OSError("a Core is already answering on this socket; it is not replaced")  # never unlink a live owner's socket
        fresh = sock_path.lstat()
        if (existing.st_dev, existing.st_ino, existing.st_ctime_ns) != (fresh.st_dev, fresh.st_ino, fresh.st_ctime_ns):
            raise OSError("the Core socket changed while it was being checked")
        sock_path.unlink()  # a leftover file nothing listens on
    server = UnixServer(str(sock_path), make_handler(api, allowed_uids if allowed_uids is not None else [os.getuid()], read_timeout), max_connections)
    try:
        if not _owned_socket_node(sock_path.lstat()):
            raise OSError("the Core socket was replaced after binding")
        os.chmod(sock_path, SOCKET_MODE)
    except OSError:
        server.server_close()
        raise
    return server
