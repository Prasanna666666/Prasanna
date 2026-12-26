"""The remote channel: a relay that only ever listens on a private or VPN address, forwards only the contract's paths, adds no authority, and keeps first-owner enrolment local to the Mac."""

from __future__ import annotations

import ast
import http.client
import re
import shutil
import socket
import tempfile
from pathlib import Path

import pytest
from conftest import KEY
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.relay import Relay, RelayRefused, permitted_bind

pytestmark = pytest.mark.criterion(11)


@pytest.mark.parametrize(
    "host, allowed",
    [
        ("127.0.0.1", True),
        ("10.1.2.3", True),
        ("172.16.0.9", True),
        ("192.168.1.20", True),
        ("169.254.10.10", True),
        ("100.64.0.1", True),  # a VPN's shared range (for example Tailscale)
        ("100.127.255.254", True),
        ("0.0.0.0", False),
        ("8.8.8.8", False),
        ("100.128.0.1", False),
        ("224.0.0.1", False),
        ("localhost", False),
        ("example.com", False),
        ("::1", False),
        ("", False),
    ],
)
def test_the_relay_will_only_listen_on_a_private_or_vpn_address(host, allowed, tmp_path):
    assert permitted_bind(host) is allowed
    if not allowed:
        with pytest.raises(RelayRefused) as e:
            Relay(host, 0, tmp_path / "s.sock")  # refused before any socket is opened
        assert e.value.code == "address_not_private"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    world = OpsWorld(tmp_path / "a")
    world.build().start()
    relay = Relay("127.0.0.1", 0, world.sock)
    relay.start()
    port = relay.server_address[1]

    class Tcp(http.client.HTTPConnection):
        def __init__(self, _path, timeout=10):
            super().__init__("127.0.0.1", port, timeout=timeout)

    monkeypatch.setattr(atlas_client, "_Unix", Tcp)
    yield world, relay, port
    relay.close()
    world.close()


def test_a_signed_request_through_the_relay_is_answered_exactly_as_on_the_mac_and_a_stranger_is_refused(rig):
    world, _relay, _port = rig
    assert world.client().consent()["grants"] == []  # the owner's signed request, over TCP
    stranger = atlas_client.AtlasClient("ignored", Ed25519PrivateKey.generate(), "stranger-client-0001", clock=world.clock)
    with pytest.raises(atlas_client.ClientError) as e:
        stranger.consent()
    assert e.value.code == "unauthenticated"  # the relay adds no authority: the Core still checks every signature


def test_the_relay_forwards_only_the_contract_and_never_the_first_owner_enrolment_or_anything_malformed(rig):
    _world, _relay, port = rig

    def raw(payload: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(payload)
            data = b""
            try:
                while chunk := s.recv(4096):
                    data += chunk
            except (TimeoutError, ConnectionResetError):
                pass
            return data

    enrol = raw(b"POST /v1/enrol HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}")
    assert enrol.startswith(b"HTTP/1.1 403")  # first-owner enrolment is local to the Mac
    assert raw(b"GET /etc/passwd HTTP/1.1\r\nHost: x\r\n\r\n").startswith(b"HTTP/1.1 403")
    assert raw(b"GET /v1/../v1/enrol HTTP/1.1\r\nHost: x\r\n\r\n").startswith(b"HTTP/1.1 403")
    assert raw(b"POST /v1/sync HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400")
    assert raw(b"POST /v1/sync HTTP/1.1\r\nHost: x\r\nContent-Length: 99999999\r\n\r\n").startswith(b"HTTP/1.1 400")
    assert raw(b"GARBAGE\r\n\r\n").startswith(b"HTTP/1.1 400")
    assert raw(b"GET /v1/version HTTP/1.1\r\nHost: x\r\n\r\n").startswith(
        b"HTTP/1.1 401"
    )  # a contract path reaches the Core, which refuses an unsigned request itself


def test_a_phone_pairs_and_syncs_through_the_relay_and_removing_it_ends_its_access(rig):
    world, _relay, _port = rig
    owner = world.client()
    offer = owner.open_pairing_offer()
    key = Ed25519PrivateKey.generate()
    from atlas_core.devices import verify_core

    device = atlas_client.AtlasClient("ignored", key, "phone-over-relay-0001", clock=world.clock)
    import base64

    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    result = device.pair_device(offer["code"], "phone-over-relay-0001", "Test phone", public, "nonce-0123456789abcdef")
    assert verify_core(offer["core_fingerprint"], _public(result["core_public_key"]), _raw(result["proof"]), key.public_key(), "nonce-0123456789abcdef")
    assert device.sync([]) == []
    owner.revoke_device("phone-over-relay-0001")
    with pytest.raises(atlas_client.ClientError) as e:
        device.sync([])
    assert e.value.code == "forbidden"
    assert KEY  # synthetic fixtures only


def _raw(text):
    import base64

    return base64.b64decode(text)


def _public(text):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    return Ed25519PublicKey.from_public_bytes(_raw(text))


def test_the_relays_body_cap_is_the_apis_own():
    from atlas_core import api, relay

    assert relay.MAX_BODY_BYTES == api.MAX_BODY_BYTES


@pytest.fixture
def fake_core():
    """A listening Unix socket in a SHORT folder (a socket path is limited to 103 bytes on macOS, which pytest's temporary folders there exceed), closed and removed whatever happens, including a setup error."""
    folder = Path(tempfile.mkdtemp(prefix="atl"))
    core = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        path = folder / "fake-core.sock"
        core.bind(str(path))
        core.listen(1)
        yield path, core
    finally:
        core.close()
        shutil.rmtree(folder, ignore_errors=True)


def test_a_reply_over_the_relay_cap_is_refused_in_full_never_cut_silently(tmp_path, monkeypatch):
    import threading

    import atlas_core.relay as relay_module

    monkeypatch.setattr(relay_module, "MAX_RESPONSE_BYTES", 1000)
    path = tmp_path / "up.sock"
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    upstream.bind(str(path))
    upstream.listen(1)

    def serve():
        conn, _ = upstream.accept()
        conn.recv(65536)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n" + b"x" * 5000)
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    relay = Relay("127.0.0.1", 0, path)
    relay.start()
    try:
        with socket.create_connection(("127.0.0.1", relay.server_address[1]), timeout=10) as client:
            client.sendall(b"GET /v1/status HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")
            reply = b""
            while chunk := client.recv(65536):
                reply += chunk
        assert reply.startswith(b"HTTP/1.1 502 Bad Gateway")
        assert b"x" * 100 not in reply
    finally:
        relay.shutdown()
        relay.server_close()
        upstream.close()


SERVER_CALLS = {
    "ThreadingHTTPServer",
    "HTTPServer",
    "TCPServer",
    "ThreadingTCPServer",
    "UDPServer",
    "ThreadingUDPServer",
    "UnixStreamServer",
    "ThreadingUnixStreamServer",
    "create_server",
}
RELAY_MODULE = "relay"  # its bind address is checked at run time by permitted_bind (tested above), never a literal wildcard


def _listening_modules() -> dict[str, set[str]]:
    """Every module under core/src, core/tools and kit/src that constructs a server or calls bind, with the literal IP-like strings it holds."""
    repo = Path(__file__).resolve().parents[2]
    found: dict[str, set[str]] = {}
    for root in (repo / "core" / "src", repo / "core" / "tools", repo / "kit" / "src"):
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            listens = any(
                (
                    isinstance(node, ast.ClassDef)
                    and any(
                        isinstance(base, (ast.Name, ast.Attribute)) and getattr(base, "id", getattr(base, "attr", "")) in SERVER_CALLS for base in node.bases
                    )
                )
                or (
                    isinstance(node, ast.Call)
                    and (
                        (isinstance(node.func, ast.Name) and node.func.id in SERVER_CALLS)
                        or (
                            isinstance(node.func, ast.Attribute)
                            and (node.func.attr in SERVER_CALLS or (node.func.attr == "bind" and node.args and isinstance(node.args[0], ast.Tuple)))
                        )
                    )
                )
                for node in ast.walk(tree)
            )
            if listens:
                literals = {
                    node.value
                    for node in ast.walk(tree)
                    if isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}|::|\[::\]|localhost|0\.0\.0\.0", node.value)
                }
                found[path.stem] = literals
    return found


def test_only_the_known_listeners_exist_and_none_binds_a_wildcard_or_public_address():
    """SEC-03: the Core, the bridges and the website listen on loopback only; the relay is the one optional private listener and refuses any other address (permitted_bind). No new listener may appear unreviewed."""
    found = _listening_modules()
    assert set(found) == {
        "local_files_bridge",
        "desktop_bridge",
        "mail_bridge",
        "provider_mail_loopback",
        "transport",
        "atlas_web",
        "atlas_compare_web",
        RELAY_MODULE,
    }, sorted(found)
    for name, literals in found.items():
        if name == RELAY_MODULE:
            continue
        for value in literals:
            if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", value):
                assert value.startswith("127."), (name, value)  # only loopback literals
            else:
                assert value == "localhost", (name, value)  # no wildcard IPv6 or name bind
    assert {"0.0.0.0", "::", "[::]"}.isdisjoint(set().union(*found.values()))
