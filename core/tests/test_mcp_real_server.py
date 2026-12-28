"""CON-01: the transport of a real MCP server. The first tests use a small loopback server that behaves as the protocol asks (greeting, session, event
stream). The last uses the protocol's own reference server when ATLAS_MCP_SERVER names its start file (the "Real checks" workflow installs it)."""

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from atlas_core.mcp_connector import McpAdapter, McpHttp, McpServerConfig, McpServers

SERVER = os.environ.get("ATLAS_MCP_SERVER", "")


class Strict(BaseHTTPRequestHandler):
    """Refuses what a real server refuses: no event-stream in Accept, no greeting, an ended session, a wrong token."""

    seen: list[str]
    sessions: set[str]

    def log_message(self, *_args):
        pass

    def _reply(self, status, message=None, session=None):
        self.send_response(status)
        if session:
            self.send_header("Mcp-Session-Id", session)
        # a notice of the server's own comes first: it must never be taken for the answer
        notice = 'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/message","params":{}}\n\n'
        body = b"" if message is None else (notice + f"event: message\ndata: {json.dumps(message)}\n\n").encode()
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        cls = type(self)
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        cls.seen.append(asked["method"])
        if self.headers["Authorization"] != "Bearer good":
            return self._reply(401)
        if "text/event-stream" not in self.headers["Accept"]:
            return self._reply(406)
        if asked["method"] == "initialize":
            session = f"s{len(cls.seen)}"
            cls.sessions.add(session)
            return self._reply(200, {"jsonrpc": "2.0", "id": asked["id"], "result": {"protocolVersion": "2025-06-18"}}, session)
        if self.headers["Mcp-Session-Id"] not in cls.sessions:
            return self._reply(404)
        if "id" not in asked:
            return self._reply(202)
        tools = {"tools": [{"name": "echo"}]}
        said = {"content": [{"type": "text", "text": "hello from the server"}]}
        return self._reply(200, {"jsonrpc": "2.0", "id": asked["id"], "result": tools if asked["method"] == "tools/list" else said})


@pytest.fixture
def strict():
    handler = type("Handler", (Strict,), {"seen": [], "sessions": set()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/mcp", handler
    server.shutdown()
    server.server_close()


def config(tool="echo"):
    return McpServerConfig("tasks-server", "work", frozenset({"127.0.0.1"}), {"tasks": tool}, {})


def test_the_server_is_greeted_once_and_its_session_is_kept_and_renewed(strict):
    address, handler = strict
    adapter = McpAdapter(config(), McpHttp(), lambda: True)
    credentials = {"address": address, "token": "good"}
    assert adapter.check(credentials) == "ok"
    assert adapter.read("tasks", credentials) == {"items": ["hello from the server"]}
    assert handler.seen == ["initialize", "notifications/initialized", "tools/list", "tools/call"]
    handler.sessions.clear()  # the server was restarted
    assert adapter.read("tasks", credentials) == {"items": ["hello from the server"]}
    assert handler.seen[4:] == ["tools/call", "initialize", "notifications/initialized", "tools/call"]


def test_a_wrong_token_is_said_and_a_session_is_not_shared_between_tokens(strict):
    address, handler = strict
    adapter = McpAdapter(config(), McpHttp(), lambda: True)
    assert adapter.check({"address": address, "token": "good"}) == "ok"
    assert adapter.check({"address": address, "token": "bad"}) == "unauthorised"
    assert handler.seen[-1] == "initialize"  # the other token's session was not used


@pytest.mark.skipif(not SERVER or shutil.which("node") is None, reason="needs the protocol's reference server (ATLAS_MCP_SERVER) and node")
def test_the_protocols_own_reference_server_is_verified_and_read():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    running = subprocess.Popen(["node", SERVER, "streamableHttp"], env=os.environ | {"PORT": str(port)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        credentials = {"address": f"http://127.0.0.1:{port}/mcp", "token": "synthetic"}
        servers = McpServers()
        servers.declare(config("get-tiny-image"), by_owner=True)
        until = time.monotonic() + 20
        while (found := servers.verify("tasks-server", credentials))["verdict"] == "unreachable" and time.monotonic() < until:
            time.sleep(0.3)
        assert found["verdict"] == "ok", found
        assert servers.approve("tasks-server", by_owner=True, digest=found["digest"])
        assert McpAdapter(config("get-tiny-image"), approved=lambda: True).read("tasks", credentials)["items"]
        servers.declare(McpServerConfig("other", "work", frozenset({"127.0.0.1"}), {"tasks": "no-such-tool"}, {}), by_owner=True)
        assert servers.verify("other", credentials)["verdict"] == "tool_missing"
    finally:
        running.terminate()
        running.wait(10)
