"""Criterion 14 over a real Unix domain socket: the folder and socket are owner-only, the peer's user id is checked, and requests are still signed.

Linux (SO_PEERCRED) is exercised here.
"""

from __future__ import annotations

import errno
import http.client
import json
import os
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from conftest import World, grant, request, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.api import CoreApi
from atlas_core.identity import ClientRegistry
from atlas_core.transport import MAX_SOCKET_PATH, peer_uid, serve_unix

pytestmark = pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="peer credentials are implemented for Linux and macOS only")


@pytest.fixture
def short_socket_folder():
    # Hosted macOS uses a long per-test temporary directory; tests of abuse
    # resistance must reach the socket checks, not fail at the path limit.
    with tempfile.TemporaryDirectory(prefix="atl", dir="/tmp") as temp:
        folder = Path(temp).resolve()
        assert len(os.fsencode(folder / "core.sock")) <= MAX_SOCKET_PATH
        yield folder


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("localhost")
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self._path)


@pytest.fixture
def served(tmp_path):
    folder = Path(tempfile.mkdtemp(prefix="atl"))  # a short path: socket paths have a small length limit
    key = Ed25519PrivateKey.generate()
    registry = ClientRegistry()
    registry.register("client-mac-0001", key.public_key())
    world = World(tmp_path, [grant("documents")])
    api = CoreApi(world.service, registry, world.log, world.clock, check_responses=True)
    started: list = []

    def start(allowed=None, **limits):
        server = serve_unix(folder / "run" / "core.sock", api, allowed, **limits)
        started.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return str(folder / "run" / "core.sock")

    start.servers = started
    start.registry = registry  # the stream tests revoke the paired device through it
    start.api = api  # and begin shutdown through it
    yield start, key, world, folder
    for server in started:
        server.shutdown()
        server.server_close()
    shutil.rmtree(folder, ignore_errors=True)


def _call(path: str, key, world, method: str, target: str, body: dict | None = None):
    raw = json.dumps(body).encode() if body is not None else b""
    conn = UnixConnection(path)
    conn.request(method, target, body=raw or None, headers=signed(key, method, target, raw, world.clock()))
    response = conn.getresponse()
    return response.status, response.read()


@pytest.mark.criterion(14)
def test_the_socket_and_its_folder_are_owner_only_and_a_signed_request_works_over_it(served):
    start, key, world, _folder = served
    path = start()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and stat.S_IMODE(os.stat(Path(path).parent).st_mode) == 0o700
    status, body = _call(path, key, world, "GET", "/v1/version")
    assert status == 200 and json.loads(body)["api_version"] == "1.0"
    status, body = _call(path, key, world, "POST", "/v1/tasks", request())
    assert status == 201 and json.loads(body)["state"] == "queued"


@pytest.mark.criterion(14)
def test_a_connection_from_a_user_that_is_not_allowed_is_refused_before_anything_is_read(served):
    start, key, world, _ = served
    path = start(allowed=[os.getuid() + 12345])
    status, _ = _call(path, key, world, "GET", "/v1/version")
    assert status == 403 and world.retriever.calls == []


@pytest.mark.criterion(14)
def test_an_unsigned_request_over_the_socket_is_refused_even_from_the_right_user(served):
    start, _, _, _ = served
    path = start()
    conn = UnixConnection(path)
    conn.request("GET", "/v1/version")
    assert conn.getresponse().status == 401


@pytest.mark.criterion(14)
def test_the_peer_user_id_is_read_from_the_kernel_not_from_anything_the_client_sends():
    a, b = socket.socketpair()
    try:
        assert peer_uid(a) == os.getuid() and peer_uid(b) == os.getuid()
    finally:
        a.close()
        b.close()


# ---- request framing and connection bounds (second independent review) -----------------------------------------------------------------------
def _raw(path: str, head: bytes, body: bytes = b"", timeout: float = 3.0) -> tuple[int | None, bytes]:
    """Send hand-written bytes over the socket; return the status line's code (None if the server closed without replying) and whatever else came back."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        data = b""
        try:
            sock.connect(path)
            sock.sendall(head + body)
            while chunk := sock.recv(65536):
                data += chunk
        except (TimeoutError, ConnectionResetError, BrokenPipeError):  # a server that closes at once may do so before the request is even sent
            pass
    return (int(data.split(b" ", 2)[1]) if data.startswith(b"HTTP/") else None), data


def _post(headers: str) -> bytes:
    return ("POST /v1/tasks HTTP/1.1\r\nHost: localhost\r\n" + headers + "\r\n").encode()


def _still_healthy(path: str, key, world) -> None:
    status, body = _call(path, key, world, "GET", "/v1/version")
    assert status == 200 and json.loads(body)["api_version"] == "1.0"


@pytest.mark.criterion(14)
def test_a_1_1_request_is_served_over_the_socket_with_the_echo_header(served):
    start, key, world, _folder = served
    path = start()
    raw = json.dumps(request()).encode()
    conn = UnixConnection(path)
    conn.request("POST", "/v1/tasks", body=raw, headers=signed(key, "POST", "/v1/tasks", raw, world.clock(), version="1.1"))
    response = conn.getresponse()
    assert response.status == 201 and response.getheader("x-atlas-api-version") == "1.1"


@pytest.mark.criterion(14)
@pytest.mark.parametrize(
    "framing",
    [
        "Content-Length: 10000000",
        "Content-Length: 65537",
        "Content-Length: -1",
        "Content-Length: abc",
        "Content-Length: 1, 2",
        "Content-Length: +5",
        "Content-Length: 5.0",
        "Content-Length: 99999999999999999999999",
        "Content-Length: " + "9" * 5000,
        "Content-Length: \u0663".encode().decode("unicode_escape"),
        "Transfer-Encoding: chunked",
        "Transfer-Encoding: gzip, chunked",
        "Content-Length: 5\r\nContent-Length: 6",
        "Content-Length: 5\r\nTransfer-Encoding: chunked",
        "X-Atlas-Api-Version: 1.1\r\nX-Atlas-Api-Version: 1.1",
    ],
)
def test_bad_request_framing_is_refused_before_any_body_is_read_and_the_server_stays_up(served, framing):
    start, key, world, _ = served
    path = start()
    status, data = _raw(path, _post(framing + "\r\n"), timeout=2.0)  # no body is ever sent: a server that tried to read one would hang until the timeout
    assert status == 400 and b"invalid_request" in data and b"connection: close" in data.lower()
    assert world.retriever.calls == []
    _still_healthy(path, key, world)


@pytest.mark.criterion(14)
def test_a_body_at_the_cap_is_still_read_and_judged_by_the_api_not_by_the_transport(served):
    start, *_ = served
    path = start()
    body = b"x" * (64 * 1024)
    status, _ = _raw(path, _post(f"Content-Length: {len(body)}\r\n"), body)
    assert status == 401  # framing accepted, then the unsigned request is refused by identity as usual


@pytest.mark.criterion(14)
def test_a_client_that_stops_sending_the_declared_body_is_dropped_after_the_read_timeout(served):
    start, key, world, _ = served
    path = start(read_timeout=0.3)
    started = time.monotonic()
    status, _ = _raw(path, _post("Content-Length: 100\r\n"), b"only ten b", timeout=5.0)  # 10 of 100 bytes, then silence
    assert time.monotonic() - started < 3.0 and status in (None, 400)
    _still_healthy(path, key, world)


@pytest.mark.criterion(14)
def test_connections_are_bounded_and_the_server_recovers_when_they_close(served):
    start, key, world, _ = served
    path = start(max_connections=2, read_timeout=5.0)
    held = []
    for _ in range(2):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(path)
        held.append(sock)  # idle connections that occupy the two slots
    time.sleep(0.2)
    status, _ = _raw(path, b"GET /v1/version HTTP/1.1\r\nHost: localhost\r\n\r\n", timeout=2.0)
    assert status is None  # a third connection is closed without being served
    for sock in held:
        sock.close()
    deadline = time.monotonic() + 5.0  # the freed slots are taken back by the server's own threads: poll until it serves again
    while True:
        try:
            _still_healthy(path, key, world)
            break
        except (AssertionError, OSError):  # under load the server may still close a freed slot's first request (BrokenPipeError): retry until the deadline
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def test_a_live_sockets_path_is_never_unlinked_but_a_stale_one_is_replaced(tmp_path):
    import socket as socketlib
    import tempfile
    from pathlib import Path

    from atlas_core.transport import serve_unix

    path = Path(tempfile.mkdtemp(prefix="atl", dir="/tmp")) / "core.sock"  # macOS limits a Unix socket path to 104 bytes; pytest's tmp_path is longer
    live = socketlib.socket(socketlib.AF_UNIX, socketlib.SOCK_STREAM)
    live.bind(str(path))
    live.listen(16)  # room for the gateway's liveness probe and the test's own connection (macOS refuses once a backlog of 1 is full)
    try:
        with pytest.raises(OSError, match="already answering"):
            serve_unix(path, object())  # type: ignore[arg-type]
        assert path.exists()  # the live owner's socket file is untouched
        probe = socketlib.socket(socketlib.AF_UNIX, socketlib.SOCK_STREAM)
        probe.connect(str(path))  # and still answers
        probe.close()
    finally:
        live.close()
    # Only a stale owned socket can be replaced; an ordinary file is never a socket.
    assert path.exists()
    server = serve_unix(path, object())  # type: ignore[arg-type]
    server.server_close()
    path.unlink()
    path.write_text("leftover")
    with pytest.raises(OSError, match="left unchanged"):
        serve_unix(path, object())  # type: ignore[arg-type]
    assert path.read_text() == "leftover"


def test_unconfirmed_or_symbolic_socket_path_is_preserved_without_binding(short_socket_folder, monkeypatch):
    from atlas_core import transport

    path = short_socket_folder / "core.sock"
    original = short_socket_folder / "protected-file"
    original.write_text("owner file")
    path.symlink_to(original)
    with pytest.raises(OSError, match="symbolic link"):
        serve_unix(path, object())  # type: ignore[arg-type]
    assert path.is_symlink() and original.read_text() == "owner file"
    path.unlink()
    path.write_text("unknown socket node")
    with pytest.raises(OSError, match="not a socket owned"):
        serve_unix(path, object())  # type: ignore[arg-type]
    assert path.read_text() == "unknown socket node"
    # Synthetic socket node in the portable environment: no real bind is required
    # to assert an inconclusive probe must not replace the path.
    monkeypatch.setattr(transport, "_owned_socket_node", lambda _: True)

    class Probe:
        def settimeout(self, _):
            pass

        def connect_ex(self, _):
            return errno.EACCES

        def close(self):
            pass

    monkeypatch.setattr(transport.socket, "socket", lambda *_args: Probe())
    with pytest.raises(OSError, match="could not be checked safely"):
        serve_unix(path, object())  # type: ignore[arg-type]
    assert path.read_text() == "unknown socket node"


def test_replaced_socket_name_is_not_unlinked_after_the_stale_file_check(short_socket_folder, monkeypatch):
    from atlas_core import transport

    path, moved = short_socket_folder / "core.sock", short_socket_folder / "old.sock"
    path.write_text("stale test node")

    def replace(name):
        name.rename(moved)
        name.write_text("replacement")
        return False

    monkeypatch.setattr(transport, "_owned_socket_node", lambda _: True)
    monkeypatch.setattr(transport, "_answers", replace)
    with pytest.raises(OSError, match="changed while it was being checked"):
        serve_unix(path, object())  # type: ignore[arg-type]
    assert path.read_text() == "replacement" and moved.read_text() == "stale test node"


def test_close_waits_for_a_request_in_flight_and_reports_one_that_outlasts_the_deadline(served):
    """Stores may only close once nothing is reading them: drain() is False while a handler is still running and True once it has finished."""
    start, _key, _world, _ = served
    path = start(max_connections=2, read_timeout=5.0)
    started_servers = start.servers
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(path)
    sock.sendall(b"GET /v1/version HTTP/1.1\r\nHost: localhost\r\n")  # a request the server is still reading: its handler is busy
    time.sleep(0.2)
    server = started_servers[0]
    assert server.drain(0.2) is False
    sock.close()
    assert server.drain(3.0) is True


# ---- CORE-01: open streams over the signed socket ------------------------------------------------------------------------------------------
def _open_stream(path, key, world, task_id):
    """A signed GET of the task's event stream over the real socket, as the paired (non-owner) device of the fixture."""
    target = f"/v1/tasks/{task_id}/events"
    conn = UnixConnection(path)
    conn.request("GET", target, headers=signed(key, "GET", target, b"", world.clock()))
    conn.sock.settimeout(5)  # set before the response takes the socket over
    response = conn.getresponse()
    assert response.status == 200
    return conn, response


def _events_until_closed(response, limit=10.0):
    """Every SSE event the server sends until it closes the stream (or the limit passes, which fails the caller's assertion)."""
    events, deadline = [], time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            line = response.fp.readline()
        except (TimeoutError, OSError):
            return events, False
        if not line:
            return events, True
        if line.startswith(b"data: "):
            events.append(json.loads(line[6:]))
    return events, False


def _queued_task(path, key, world):
    status, body = _call(path, key, world, "POST", "/v1/tasks", request(key="idem-socket-stream-1"))
    assert status in (200, 201)
    return json.loads(body)["task_id"]  # nothing runs it: its stream stays open and idle after the first event


def _first_event(response):
    """Read the events the stream sends before it goes idle: up to and including the queued-state event of the never-run task."""
    while True:
        line = response.fp.readline()
        if not line:
            raise AssertionError("the stream closed before its queued-state event")  # an early EOF fails the test instead of spinning
        if line.startswith(b"data: "):
            event = json.loads(line[6:])
            if event.get("type") == "state" and event.get("state") == "queued":
                return event


def test_an_idle_signed_stream_of_a_paired_device_closes_when_the_device_is_revoked(served):
    start, key, world, _ = served
    path = start()
    task = _queued_task(path, key, world)
    conn, response = _open_stream(path, key, world, task)
    assert _first_event(response)["type"] == "state"
    start.registry.revoke("client-mac-0001")
    events, closed = _events_until_closed(response)
    conn.close()
    assert closed and events == []  # closed on the next poll, nothing further delivered


def test_an_idle_signed_stream_closes_when_the_device_source_ceiling_no_longer_covers_the_task(served, monkeypatch):
    start, key, world, _ = served
    path = start()
    task = _queued_task(path, key, world)
    conn, response = _open_stream(path, key, world, task)
    _first_event(response)
    monkeypatch.setattr(world.service, "device_may_ask", lambda sources: False)  # the policy data for devices narrowed
    events, closed = _events_until_closed(response)
    conn.close()
    assert closed and events == []


def test_no_final_payload_reaches_a_device_revoked_while_the_final_event_is_being_prepared(served, monkeypatch):
    start, key, world, _ = served
    path = start()
    task = _queued_task(path, key, world)
    conn, response = _open_stream(path, key, world, task)
    _first_event(response)
    real = world.service.guard_delivery

    def revoke_during_preparation(task_id, event):
        out = real(task_id, event)
        if event["type"] == "final":
            start.registry.revoke("client-mac-0001")  # lands after the material reads, before the event leaves
        return out

    monkeypatch.setattr(world.service, "guard_delivery", revoke_during_preparation)
    world.service.run(task)
    events, closed = _events_until_closed(response)
    conn.close()
    assert closed and not any(e["type"] == "final" for e in events)


def test_a_still_entitled_device_keeps_receiving_its_stream_to_the_final_answer(served):
    start, key, world, _ = served
    path = start()
    task = _queued_task(path, key, world)
    conn, response = _open_stream(path, key, world, task)
    _first_event(response)
    world.service.run(task)
    events, closed = _events_until_closed(response)
    conn.close()
    assert closed and events and events[-1]["type"] == "final"


def test_an_already_open_signed_stream_closes_when_the_core_begins_to_shut_down(served):
    """CORE-01: the stream is open and idle over the signed socket; the Core begins its shutdown. The stream ends and nothing further is sent."""
    start, key, world, _ = served
    path = start()
    task = _queued_task(path, key, world)
    conn, response = _open_stream(path, key, world, task)
    _first_event(response)
    start.api.begin_shutdown()
    events, closed = _events_until_closed(response)
    conn.close()
    assert closed and events == []


def test_private_socket_directory_symlink_is_refused_without_changing_target(short_socket_folder):
    target = short_socket_folder / "destination"
    target.mkdir(mode=0o755)
    before = target.stat().st_mode
    alias = short_socket_folder / "socket-parent"
    alias.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError) as exc:
        serve_unix(alias / "s", None)
    assert exc.value.errno in {errno.ELOOP, errno.ENOTDIR}
    assert target.stat().st_mode == before
    assert list(target.iterdir()) == []


def test_private_socket_closes_bound_server_without_removing_a_replacement(short_socket_folder, monkeypatch):
    from atlas_core import transport

    closed = []

    class BoundServer:
        def __init__(self, path, *_args):
            Path(path).write_text("replacement")

        def server_close(self):
            closed.append(True)

    monkeypatch.setattr(transport, "UnixServer", BoundServer)
    path = short_socket_folder / "s"
    with pytest.raises(OSError, match="replaced after binding"):
        serve_unix(path, None)
    assert closed == [True]
    assert path.read_text() == "replacement"


def test_local_transport_calls_delivery_guard_before_emitting_any_headers_or_private_bytes():
    from io import BytesIO

    from atlas_core.api import Response
    from atlas_core.errors import CoreError
    from atlas_core.transport import LocalHandler

    events = []
    handler = object.__new__(LocalHandler)
    handler.wfile = BytesIO()
    handler.send_response = lambda status: events.append(("status", status))
    handler.send_header = lambda key, value: events.append((key, value))
    handler.end_headers = lambda: events.append(("end", None))

    def refused():
        events.append(("control", "checked"))
        raise CoreError("source_denied")

    LocalHandler._reply(handler, Response(200, {"private-header": "private value"}, b"known private fixture", delivery_guard=refused))
    assert events[:2] == [("control", "checked"), ("status", 403)]
    assert not any(key == "private-header" for key, _value in events)
    assert b"known private fixture" not in handler.wfile.getvalue()
    assert json.loads(handler.wfile.getvalue())["code"] == "source_denied"
