"""R2: the local servers close idle connections, bound their request threads, stop on SIGTERM, and every bridge and sample server gets a socket timeout."""

from __future__ import annotations

# ruff: noqa: I001  (local imports are intentionally scoped inside the server test)

import socket
import sys
import threading
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_web  # noqa: E402


def _idle_handler(timeout: float):
    return type("IdleHandler", (atlas_web.Handler,), {"timeout": timeout})


def test_the_web_handler_has_a_request_socket_timeout():
    assert atlas_web.Handler.timeout is not None
    assert 0 < atlas_web.Handler.timeout <= 60


def test_an_idle_connection_is_closed_by_the_server_instead_of_held_open():
    server = atlas_web.BoundedThreadingHTTPServer(("127.0.0.1", 0), _idle_handler(0.3))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = socket.create_connection(server.server_address, timeout=5)
        started = time.monotonic()
        assert client.recv(1) == b""  # the server closed it; it did not wait for the client
        assert time.monotonic() - started < 4
        client.close()
    finally:
        server.shutdown()
        server.server_close()


def test_the_request_threads_are_bounded_and_a_connection_beyond_the_limit_gets_503():
    server = atlas_web.BoundedThreadingHTTPServer(("127.0.0.1", 0), _idle_handler(5), max_threads=2)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    held = []
    try:
        for _ in range(2):  # two silent connections take both request threads
            held.append(socket.create_connection(server.server_address, timeout=5))
        time.sleep(0.3)
        extra = socket.create_connection(server.server_address, timeout=3)
        extra.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        reply = extra.recv(200)
        assert reply.startswith(b"HTTP/1.1 503"), reply
        extra.close()
    finally:
        for client in held:
            client.close()
        server.shutdown()
        server.server_close()


def test_a_stop_request_ends_the_serving_loop_so_the_server_can_close():
    server = atlas_web.BoundedThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    atlas_web._request_stop(server)  # what the SIGTERM handler calls
    thread.join(timeout=5)
    assert not thread.is_alive()
    server.server_close()


def test_every_bridge_server_has_a_socket_timeout(tmp_path):
    from atlas_core.desktop_bridge import DesktopBridge
    from atlas_core.local_files_bridge import LocalFilesBridge  # noqa: I001
    from atlas_core.mail_bridge import MailBridge  # noqa: I001

    bridges = [
        DesktopBridge(lister=list),
        MailBridge(messages=list, index=None),
        LocalFilesBridge(tmp_path),
    ]
    try:
        for bridge in bridges:
            timeout = bridge._server.RequestHandlerClass.timeout
            assert timeout is not None and 0 < timeout <= 60, type(bridge).__name__
    finally:
        for bridge in bridges:
            bridge._server.server_close()


def test_the_sample_shop_server_has_a_socket_timeout():
    from atlas_compare_web import SampleShops

    shops = SampleShops()
    try:
        assert shops._httpd.RequestHandlerClass.timeout is not None
    finally:
        shops.close()
