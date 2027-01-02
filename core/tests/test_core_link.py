"""SCR-06: the website's signed link to the Core. A real Unix-socket server verifies each request with the Core's own ClientRegistry, so a
mis-signed call fails here exactly as it would against the Core. Synthetic data only."""

import json
import os
import socketserver
import sys
import tempfile
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
from atlas_core_link import LinkError, load_owner_key

from atlas_core.identity import ClientRegistry

NOW = datetime(2026, 12, 21, 9, 0, 0, tzinfo=UTC)
REPLIES = {
    ("GET", "/v1/health/summary"): {"state": "ready", "measures": [], "reading_count": 0},
    ("GET", "/v1/finance/summary"): {"state": "empty", "computed_by_code": True, "transaction_count": 0},
    ("POST", "/v1/travel/compare"): {"status": "supplied_quotes_only", "options": [], "lowest_cost_ids": []},
    ("GET", "/v1/private/unlisted"): {"secret": "must never be asked for"},
}


def _core(tmp: Path, owner_public, seen: list):
    registry = ClientRegistry()
    registry.register("atlas-website", owner_public, owner=True)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            return

        def _answer(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            seen.append((self.command, self.path))
            try:
                registry.verify_request(self.command, self.path, self.headers, body, NOW, version="1.1")
            except Exception:
                return self._send(401, {"code": "unauthorised"})
            reply = REPLIES.get((self.command, self.path))
            return self._send(200 if reply else 404, reply or {"code": "not_found"})

        def _send(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("x-atlas-api-version", "1.1")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = _answer
        do_POST = _answer

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    short = Path(tempfile.mkdtemp(prefix="core-link-", dir="/tmp"))  # Unix socket paths are short
    server = Server(str(short / "core.sock"), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, short / "core.sock"


@pytest.fixture
def core(tmp_path):
    key = Ed25519PrivateKey.generate()
    seen: list = []
    server, socket_path = _core(tmp_path, key.public_key(), seen)
    try:
        yield key, socket_path, seen
    finally:
        server.shutdown()
        server.server_close()
        os.unlink(socket_path)
        os.rmdir(socket_path.parent)


def _key_file(tmp_path, key, mode=0o600, name="owner.key"):
    path = tmp_path / name
    path.write_bytes(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))
    os.chmod(path, mode)
    return path


def test_a_signed_health_summary_is_accepted_by_the_core_and_returned(tmp_path, core):
    key, socket_path, seen = core
    link = atlas_core_link.connect(socket_path, _key_file(tmp_path, key))
    link._client._clock = lambda: NOW
    assert link.fetch("/v1/health/summary") == REPLIES[("GET", "/v1/health/summary")]
    assert seen[-1] == ("GET", "/v1/health/summary")


def test_a_signed_travel_comparison_is_posted_and_returned(tmp_path, core):
    key, socket_path, _seen = core
    link = atlas_core_link.connect(socket_path, _key_file(tmp_path, key))
    link._client._clock = lambda: NOW
    assert link.post("/v1/travel/compare", {"currency": "EUR", "options": []})["status"] == "supplied_quotes_only"


def test_a_path_outside_the_three_screens_is_never_sent(tmp_path, core):
    key, socket_path, seen = core
    link = atlas_core_link.connect(socket_path, _key_file(tmp_path, key))
    link._client._clock = lambda: NOW
    assert link.fetch("/v1/private/unlisted") is None
    assert link.post("/v1/health/summary", {}) is None
    assert seen == []


def test_a_core_that_refuses_the_signature_gives_not_connected(tmp_path, core):
    _key, socket_path, _seen = core
    other = Ed25519PrivateKey.generate()  # not the enrolled owner key
    link = atlas_core_link.connect(socket_path, _key_file(tmp_path, other))
    link._client._clock = lambda: NOW
    assert link.fetch("/v1/health/summary") is None


def test_no_core_running_gives_not_connected_not_an_error(tmp_path):
    link = atlas_core_link.connect(Path("/tmp/no-such-core.sock"), _key_file(tmp_path, Ed25519PrivateKey.generate()))
    assert link.fetch("/v1/finance/summary") is None


def test_the_owner_key_file_must_be_private_and_not_a_link(tmp_path):
    key = Ed25519PrivateKey.generate()
    open_key = _key_file(tmp_path, key, mode=0o644, name="open.key")
    with pytest.raises(LinkError):
        load_owner_key(open_key)
    private = _key_file(tmp_path, key, mode=0o600, name="private.key")
    link = tmp_path / "linked.key"
    os.symlink(private, link)
    with pytest.raises(LinkError):
        load_owner_key(link)
    assert load_owner_key(private).public_key() == key.public_key()


def test_the_internet_setting_path_is_allowed_to_be_read_and_changed():
    """Settings shows the Internet switch and the home page reads it; without these entries the switch always showed unavailable (PR #8 supplemental review, 22 Dec 2026)."""
    import atlas_core_link

    path = "/v1/settings/public-research"
    assert path in atlas_core_link.FETCH_PATHS
    assert path in atlas_core_link.POST_PATHS
