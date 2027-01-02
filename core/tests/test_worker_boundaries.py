"""PRD-4-17: the internet-facing and untrusted-input workers are confined by the operating system, and the permitted research task still works through them."""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from atlas_core import fetch_worker, public_parser, sandbox
from atlas_core.egress import Denied, EgressGateway, TaintSet
from atlas_core.fetch_worker import IsolatedTransport

LINUX = pytest.mark.skipif(not sys.platform.startswith("linux") or sandbox.landlock_abi() < 4, reason="Landlock with TCP rules is the Linux mechanism")
PAGE = b"<html><body><p>Public museum hours</p></body></html>"
HELPER = Path(__file__).parent / "fetch_worker_fixture.py"
CANARY = "synthetic-private-canary"


def _certificate(tmp_path):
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
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("museum.example"), x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    certificate, private = tmp_path / "cert.pem", tmp_path / "key.pem"
    certificate.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return certificate, private


@pytest.fixture
def site(tmp_path):
    """A local TLS server standing in for a public site; records each request it receives."""
    certificate, private = _certificate(tmp_path)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, private)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    seen: list[bytes] = []

    def serve() -> None:
        while True:
            try:
                raw, _ = listener.accept()
            except OSError:
                return
            try:
                with context.wrap_socket(raw, server_side=True) as tls:
                    tls.settimeout(10)
                    if request := tls.recv(4096):
                        seen.append(request)
                        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(PAGE) + PAGE)
            except OSError:
                pass

    threading.Thread(target=serve, daemon=True).start()
    yield listener.getsockname()[1], certificate, seen
    listener.close()


def _transport(port: int, certificate: Path) -> IsolatedTransport:
    transport = IsolatedTransport()
    transport.command = (sys.executable, "-P", "-B", str(HELPER), str(port), str(certificate))
    return transport


@LINUX
def test_a_permitted_research_read_runs_through_the_confined_fetch_and_parser_workers(site):
    port, certificate, seen = site
    gateway = EgressGateway(_transport(port, certificate), resolve=lambda _host: ["93.184.216.34"])
    document = gateway.fetch("https://museum.example/hours", TaintSet())
    assert document.text == "Public museum hours"
    assert len(seen) == 1 and seen[0].startswith(b"GET /hours HTTP/1.1\r\n")
    assert b"Cookie" not in seen[0] and b"Authorization" not in seen[0]


@LINUX
def test_the_confined_fetch_worker_cannot_read_write_listen_or_reach_other_services(tmp_path):
    canary = tmp_path / "core.db"
    canary.write_text(CANARY)
    env = {"PYTHONPATH": str(Path(fetch_worker.__file__).resolve().parents[1])}
    done = subprocess.run(
        [sys.executable, "-P", "-B", str(HELPER), "4443", _certificate(tmp_path)[0], "probe", str(canary)], env=env, cwd="/", capture_output=True, check=True
    )
    assert json.loads(done.stdout) == {
        "confined": fetch_worker.CONFINED,
        "read": True,
        "write": True,
        "other_port": True,
        "listen": True,
        "local_socket": True,
    }


@LINUX
def test_permission_withdrawn_before_sending_stops_the_request_and_an_unconfined_worker_is_refused(site, monkeypatch):
    port, certificate, seen = site
    transport = _transport(port, certificate)

    class Withdrawn(RuntimeError):
        pass

    def withdrawn() -> None:
        raise Withdrawn

    with pytest.raises(Withdrawn):
        transport.get("https://museum.example/", 1000, address="93.184.216.34", deadline=fetch_worker.monotonic() + 10, still_allowed=withdrawn)
    assert seen == []
    monkeypatch.setattr(fetch_worker, "CONFINED", "something else")
    with pytest.raises(OSError, match="unconfined"):
        transport.get("https://museum.example/", 1000, address="93.184.216.34", deadline=fetch_worker.monotonic() + 10)


def test_a_dead_fetch_worker_is_a_refusal_and_the_core_never_fetches_instead(monkeypatch):
    transport = IsolatedTransport()
    transport.command = (sys.executable, "-c", "raise SystemExit(1)")
    monkeypatch.setattr(fetch_worker.UrllibTransport, "get", lambda *a, **k: pytest.fail("fetched in the Core"))
    gateway = EgressGateway(transport, resolve=lambda _host: ["93.184.216.34"])
    with pytest.raises(Denied, match="unavailable"):
        gateway.fetch("https://museum.example/hours", TaintSet())


def test_every_core_public_transport_is_the_isolated_one():
    from atlas_core.research_settings import ResearchSettings

    src = Path(fetch_worker.__file__).parent
    for path in src.glob("*.py"):
        if path.name not in {"egress.py", "fetch_worker.py"}:
            assert "UrllibTransport()" not in path.read_text(), path.name
    assert (src / "host.py").read_text().count("IsolatedTransport()") == 2
    assert "IsolatedTransport()" in Path(sys.modules[ResearchSettings.__module__].__file__).read_text()


def _probe(body: str, *args: str) -> list[str]:
    env = {"PYTHONPATH": os.pathsep.join(public_parser._import_paths())}
    done = subprocess.run([sys.executable, "-P", "-c", body, *args], env=env, cwd="/", input=b"x", capture_output=True, check=True)
    return done.stdout.decode().split()


@LINUX
def test_the_public_parser_and_document_parser_cannot_read_the_cores_files(tmp_path):
    canary = tmp_path / "core.db"
    canary.write_text(CANARY)
    parser = "import sys\nfrom atlas_core import public_parser as p\np._confine()\ntry:\n open(sys.argv[1]).read()\nexcept PermissionError:\n print('denied')"
    assert _probe(parser, str(canary)) == ["denied"]
    document = (
        "import sys\nfrom atlas_core import document_worker as d\n"
        "def read(suffix, data):\n"
        " try:\n  open(sys.argv[1]).read()\n except PermissionError:\n  return b'denied'\n return b'readable'\n"
        "d._encoded_extraction = read\nd.main('.pdf')"
    )
    assert _probe(document, str(canary)) == ["denied"]


@LINUX
def test_the_browser_worker_reads_no_private_file_and_writes_only_its_own_home(tmp_path):
    canary, home = tmp_path / "core.db", tmp_path / "home"
    canary.write_text(CANARY)
    home.mkdir()
    body = (
        "import os, sys\nfrom atlas_core import browser_worker as b\nos.environ['HOME'] = sys.argv[2]\nprint(b.confine(None))\n"
        "for path, mode in ((sys.argv[1], 'r'), (sys.argv[1] + '.new', 'w')):\n"
        " try:\n  open(path, mode)\n except PermissionError:\n  print('denied')\n"
        "open(sys.argv[2] + '/own', 'w').write('x'); print('own')"
    )
    assert _probe(body, str(canary), str(home)) == ["landlock", "denied", "denied", "own"]


def test_the_macos_candidate_profile_is_deny_by_default_and_only_the_fetch_worker_may_connect():
    parser = sandbox.mac_worker_candidate_profile([], python=sys.executable, remote_https=False)
    fetch = sandbox.mac_worker_candidate_profile([], python=sys.executable, remote_https=True)
    for profile in (parser, fetch):
        assert profile.startswith("(version 1)(deny default)") and "(allow default)" not in profile
        assert '/Users"' not in profile and '(allow file-write-data (literal "/dev/null"))' in profile
        assert profile.count("file-write") == 1
    assert "network" not in parser
    assert '(allow network-outbound (remote tcp "*:443"))' in fetch and "network-inbound" not in fetch


def test_the_macos_document_and_browser_candidate_profiles_are_deny_by_default():
    document = sandbox.mac_document_candidate_profile(sys.executable)
    browser = sandbox.mac_browser_candidate_profile(
        [], python=sys.executable, executable="/Applications/Chromium.app/Contents/MacOS/Chromium", home="/var/folders/atlas-worker-home"
    )
    for profile in (document, browser):
        assert profile.startswith("(version 1)(deny default)") and "(allow default)" not in profile and "(deny " not in profile.replace("(deny default)", "")
        assert '/Users"' not in profile and '/private/var/folders"' not in profile.replace('"/private/var/folders/atlas-worker-home"', "")
        assert "mach-lookup" not in profile
    assert "network" not in document and document.count("file-write") == 1  # /dev/null only
    assert '(allow network-outbound (remote tcp "*:443"))' in browser and "network-inbound" not in browser and "network-bind" not in browser
    assert "network-outbound" not in document


def test_the_browser_candidate_accepts_its_own_home_beneath_a_temporary_root():
    home = "/private/var/folders/xy/T/atlas-worker-home-1"
    profile = sandbox.mac_browser_candidate_profile([], python=sys.executable, executable="/opt/chromium/chrome", home=home)
    assert '(allow file-write* (subpath "/private/var/folders/xy/T/atlas-worker-home-1"))' in profile


def test_the_browser_candidate_writes_only_its_own_home_and_runs_only_its_browser(tmp_path):
    home, chromium = str(tmp_path / "home"), "/opt/chromium/chrome"
    profile = sandbox.mac_browser_candidate_profile([], python=sys.executable, executable=chromium, home=home)
    assert f'(allow file-write* (subpath "{Path(home).resolve()}"))' in profile
    assert profile.count("file-write*") == 1
    assert f'(literal "{chromium}")' in profile


def test_a_candidate_profile_refuses_a_root_or_private_folder_as_its_writable_or_executable_scope():
    for kwargs in (
        {"writable": ["/"]},
        {"writable": ["/Users/owner"]},
        {"writable": ["/private/var/folders"]},
        {"writable": ["/Users/owner/../owner"]},
        {"writable": ["/Volumes/External/atlas"]},
        {"executables": ["/"]},
        {"executables": ["/Users/owner/bin/tool"]},
    ):
        with pytest.raises(sandbox.SandboxUnavailable):
            sandbox.mac_worker_candidate_profile([], python=sys.executable, remote_https=True, **kwargs)


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac qualification of the candidate profile")
def test_mac_qualification_the_candidate_profile_runs_the_parser_and_refuses_private_reads(tmp_path):
    canary = tmp_path / "core.db"
    canary.write_text(CANARY)
    roots = public_parser._import_paths()
    profile = sandbox.mac_worker_candidate_profile(roots, python=sys.executable, remote_https=False)
    body = "import sys\nfrom atlas_core import public_parser\nprint('ran')\ntry:\n open(sys.argv[1]).read()\nexcept PermissionError:\n print('denied')"
    done = subprocess.run(
        ["/usr/bin/sandbox-exec", "-p", profile, sys.executable, "-P", "-c", body, str(canary)],
        env={"PYTHONPATH": os.pathsep.join(roots)},
        cwd="/",
        capture_output=True,
        check=True,
    )
    assert done.stdout.decode().split() == ["ran", "denied"]


def test_the_browser_worker_process_confines_itself_at_its_entry_point():
    from atlas_core import browser_worker

    assert "sys.exit(main(confine))" in Path(browser_worker.__file__).read_text()
