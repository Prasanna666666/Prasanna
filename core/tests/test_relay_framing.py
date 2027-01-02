"""Private relay contract tests use bounded in-memory requests, no active listeners."""

from pathlib import Path

import pytest

from atlas_core.relay import MAX_HEAD_BYTES, RelayRefused, _declared, _read_request, permitted_bind


def test_one_well_formed_core_request_has_an_unambiguous_length():
    raw = b"POST /v1/tasks HTTP/1.1\r\nHost: atlas\r\nContent-Length: 2"
    assert _declared(raw) == 2
    assert _declared(raw + b"\r\nContent-Length: 2") is None
    assert _declared(raw + b"\r\nNo-colon") is None
    with pytest.raises(RelayRefused, match="path_not_forwarded"):
        _declared(b"POST /v1/enrol HTTP/1.1\r\nHost: atlas")


class Conn:
    def __init__(self, chunks):
        self.chunks = iter(chunks)

    def recv(self, count):
        return next(self.chunks, b"")[:count]


def test_excess_request_bytes_or_large_header_are_never_forwarded():
    from time import monotonic

    line = b"POST /v1/tasks HTTP/1.1\r\nHost: atlas\r\nContent-Length: 2\r\n\r\n"
    assert _read_request(Conn([line + b"{}"]), monotonic() + 1) == line + b"{}"
    assert _read_request(Conn([line + b"{}extra"]), monotonic() + 1) is None
    big = b"x" * (MAX_HEAD_BYTES + 4)
    chunks = [big[start : start + 4096] for start in range(0, len(big), 4096)]
    assert _read_request(Conn([*chunks, b"\r\n\r\n"]), monotonic() + 1) is None


def test_relay_bind_never_treats_unspecified_or_documentation_ips_as_private():
    assert permitted_bind("127.0.0.1") and permitted_bind("10.4.2.1") and permitted_bind("100.88.20.10")
    assert not permitted_bind("0.0.0.0") and not permitted_bind("203.0.113.2")
    assert not permitted_bind("localhost") and not permitted_bind("8.8.8.8")


def _fixture_certificate(tmp_path):
    import ipaddress
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Atlas local test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    certificate, private = tmp_path / "test-cert.pem", tmp_path / "test-key.pem"
    certificate.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    private.chmod(0o600)
    return certificate, private


def test_private_relay_tls_uses_platform_trust_and_a_real_in_memory_tls_handshake(tmp_path):
    import ssl

    from atlas_core.relay import relay_tls

    cert, key = _fixture_certificate(tmp_path)
    server_context = relay_tls(cert, key)
    assert server_context.minimum_version == ssl.TLSVersion.TLSv1_2
    client_context = ssl.create_default_context(cafile=str(cert))
    client_context.set_alpn_protocols(["http/1.1"])
    client_in, client_out, server_in, server_out = (ssl.MemoryBIO() for _ in range(4))
    client = client_context.wrap_bio(client_in, client_out, server_hostname="127.0.0.1")
    server = server_context.wrap_bio(server_in, server_out, server_side=True)
    ready = set()
    for _ in range(12):
        for endpoint, outgoing, incoming in ((client, client_out, server_in), (server, server_out, client_in)):
            if endpoint not in ready:
                try:
                    endpoint.do_handshake()
                    ready.add(endpoint)
                except ssl.SSLWantReadError:
                    pass
            if wire := outgoing.read():
                incoming.write(wire)
        if len(ready) == 2:
            break
    assert len(ready) == 2
    assert client.selected_alpn_protocol() == server.selected_alpn_protocol() == "http/1.1"
    assert client.version() in {"TLSv1.2", "TLSv1.3"}
    client.write(b"GET /v1/version HTTP/1.1\r\nHost: atlas\r\n\r\n")
    ciphertext = client_out.read()
    assert b"/v1/version" not in ciphertext
    server_in.write(ciphertext)
    assert b"/v1/version" in server.read(4096)


def test_partial_or_unreadable_tls_configuration_never_opens_plain_listener(tmp_path, monkeypatch):
    from atlas_core import serve

    cert, key = _fixture_certificate(tmp_path)
    connects = []
    monkeypatch.setattr(serve, "Relay", lambda *args, **kwargs: connects.append((args, kwargs)))
    assert serve._start_relay("127.0.0.1:8443", tmp_path / "s", str(cert), None) is None
    key.chmod(0o644)
    assert serve._start_relay("127.0.0.1:8443", tmp_path / "s", str(cert), str(key)) is None
    key.chmod(0o600)
    alias = tmp_path / "linked-key"
    alias.symlink_to(key)
    assert serve._start_relay("127.0.0.1:8443", tmp_path / "s", str(cert), str(alias)) is None
    assert connects == []


def test_relay_reserves_worker_capacity_before_dispatching(tmp_path, monkeypatch):
    import socket
    import socketserver
    from threading import BoundedSemaphore

    from atlas_core.relay import Relay

    new = object.__new__(Relay)
    new.slots = BoundedSemaphore(1)
    started, closed = [], []
    monkeypatch.setattr(socketserver.ThreadingTCPServer, "process_request", lambda _self, connection, address: started.append(connection))
    monkeypatch.setattr(socketserver.ThreadingTCPServer, "process_request_thread", lambda *_args: None)
    monkeypatch.setattr(Relay, "shutdown_request", lambda _self, connection: closed.append(connection))
    with socket.socket() as first, socket.socket() as over_limit, socket.socket() as second:
        new.process_request((b"not TCP", over_limit), ("127.0.0.1", 1))
        assert not started and not closed
        new.process_request(first, ("127.0.0.1", 1))
        new.process_request(over_limit, ("127.0.0.1", 2))
        assert started == [first] and closed == [over_limit]
        new.process_request_thread(first, ("127.0.0.1", 1))
        new.process_request(second, ("127.0.0.1", 3))
        assert started == [first, second]


@pytest.mark.parametrize("host", ["10.1.2.3", "172.16.0.9", "192.168.1.20", "100.64.0.1"])
def test_a_private_or_vpn_address_is_never_served_in_plaintext(host, tmp_path):
    from atlas_core import serve
    from atlas_core.relay import Relay

    with pytest.raises(RelayRefused) as refused:
        Relay(host, 0, tmp_path / "s.sock")  # refused before any socket is opened
    assert refused.value.code == "tls_required"
    assert serve._start_relay(f"{host}:8443", tmp_path / "s", None, None) is None
    cert, _key = _fixture_certificate(tmp_path)
    assert serve._start_relay(f"{host}:8443", tmp_path / "s", str(cert), None) is None


def test_loopback_stays_plain_for_the_macs_own_clients(tmp_path):
    from atlas_core.relay import Relay

    relay = Relay("127.0.0.1", 0, tmp_path / "s.sock")
    try:
        assert relay.tls is None
    finally:
        relay.server_close()


def test_a_tls_relay_on_loopback_forwards_over_tls_and_gives_plaintext_clients_nothing(tmp_path):
    import shutil
    import socket
    import ssl
    import tempfile
    import threading

    from atlas_core.relay import Relay, relay_tls

    work = Path(tempfile.mkdtemp(prefix="atr-", dir="/tmp"))  # short path: AF_UNIX limit
    try:
        cert, key = _fixture_certificate(tmp_path)
        upstream_path = work / "core.sock"
        reply = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        upstream.bind(str(upstream_path))
        upstream.listen(4)

        def core() -> None:
            while True:
                try:
                    conn, _ = upstream.accept()
                except OSError:
                    return
                with conn:
                    data = b""
                    while b"\r\n\r\n" not in data:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    conn.sendall(reply)

        threading.Thread(target=core, daemon=True).start()
        relay = Relay("127.0.0.1", 0, upstream_path, tls=relay_tls(cert, key))
        relay.start()
        port = relay.server_address[1]
        request = b"GET /v1/version HTTP/1.1\r\nHost: atlas\r\n\r\n"
        try:
            context = ssl.create_default_context(cafile=str(cert))
            context.set_alpn_protocols(["http/1.1"])
            with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
                with context.wrap_socket(raw, server_hostname="127.0.0.1") as channel:
                    channel.sendall(request)
                    answer = b""
                    while chunk := channel.recv(4096):
                        answer += chunk
            assert answer == reply
            with socket.create_connection(("127.0.0.1", port), timeout=10) as plain:
                plain.sendall(request)
                plain.shutdown(socket.SHUT_WR)
                leaked = b""
                try:
                    while chunk := plain.recv(4096):
                        leaked += chunk
                except OSError:
                    pass
            assert b"HTTP/" not in leaked and b"/v1/version" not in leaked
        finally:
            relay.close()
            upstream.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
