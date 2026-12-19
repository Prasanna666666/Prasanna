"""Disposable Apple CI fixture. No Atlas inputs, installed process, or production trust."""

from __future__ import annotations

import os
import platform
import plistlib
import re
import select
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "parser_boundary"
_ENTITLEMENTS = {"com.apple.security.app-sandbox": True}
_SERVICE_NAME = "org.atlas.fixture.parser-boundary"
_ZERO_HASH = "0" * 40
_REQUIREMENT_REFUSED = 3  # codesign: valid signature, failed requirement
_STATUS = rb"(refused|admitted|unavailable|invalid)"
_REPORT = re.compile(
    rb"fixture marker; read=" + _STATUS + rb" write=" + _STATUS + rb" tcp=" + _STATUS + rb" udp=" + _STATUS + rb" own-temp-write=" + _STATUS + rb"\n"
)


def _run(*args: str, seconds: int = 20) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - fixed programs/argv and disposable fixture
        args, stdin=subprocess.DEVNULL, capture_output=True, timeout=seconds, check=False
    )


def _result(stage: str, *, filesystem: bool = False, wrong_pin: bool = False) -> dict[str, str | bool]:
    return {
        "stage": stage,
        "external_filesystem_denial": filesystem,
        "wrong_service_pin_refused": wrong_pin,
        "production_attestation": False,
    }


class BoundaryFixtureError(Exception):
    """Fixed stage codes only; never returns tool output or fixture paths."""


def _require(condition: bool, stage: str) -> None:
    if not condition:
        raise BoundaryFixtureError(stage)


def _plist(path: Path, identifier: str, executable: str, bundle_type: str, **extras: object) -> None:
    data = {"CFBundleIdentifier": identifier, "CFBundleExecutable": executable, "CFBundlePackageType": bundle_type, "CFBundleVersion": "1"}
    path.write_bytes(plistlib.dumps(data | extras))


def _build_and_verify(root: Path, port: int) -> tuple[Path, str]:
    bundle = root / "FixtureHost.app"
    xpc = bundle / "Contents" / "XPCServices" / "FixtureProbe.xpc"
    host_binary = bundle / "Contents" / "MacOS" / "FixtureHost"
    service_binary = xpc / "Contents" / "MacOS" / "FixtureService"
    _require(plistlib.loads((_FIXTURE / "FixtureService.entitlements").read_bytes()) == _ENTITLEMENTS, "fixture entitlement declaration invalid")
    for target, flags in ((host_binary, ()), (service_binary, ("-D", "FIXTURE_SERVICE"))):
        target.parent.mkdir(parents=True)
        build = _run(
            "/usr/bin/xcrun",
            "swiftc",
            "-parse-as-library",
            "-target",
            "arm64-apple-macosx15.0",
            *flags,
            str(_FIXTURE / "BoundaryRuntime.swift"),
            "-o",
            str(target),
            seconds=45,
        )
        _require(build.returncode == 0, "runtime service compile failed" if flags else "runtime host compile failed")
    _plist(bundle / "Contents" / "Info.plist", _SERVICE_NAME + "-host", "FixtureHost", "APPL")
    _plist(
        xpc / "Contents" / "Info.plist",
        _SERVICE_NAME,
        "FixtureService",
        "XPC!",
        XPCService={"ServiceType": "Application", "RunLoopType": "NSRunLoop"},
        FixtureSyntheticRoot=str(root),
        FixtureLoopbackPort=port,
    )
    return host_binary, _sign_and_pin(bundle, xpc)


def _sign_and_pin(bundle: Path, xpc: Path) -> str:
    codesign = "/usr/bin/codesign"
    service = _run(codesign, "--force", "--sign", "-", "--timestamp=none", "--entitlements", str(_FIXTURE / "FixtureService.entitlements"), str(xpc))
    _require(service.returncode == 0, "nested fixture signature failed")
    _require(_run(codesign, "--force", "--sign", "-", "--timestamp=none", str(bundle)).returncode == 0, "outer fixture signature failed")
    _require(_run(codesign, "--verify", "--deep", "--strict", str(bundle)).returncode == 0, "fixture bundle signature verification failed")
    service_entitlements = _run(codesign, "--display", "--entitlements", "-", "--xml", str(xpc))
    host_entitlements = _run(codesign, "--display", "--entitlements", "-", "--xml", str(bundle))
    _require(service_entitlements.returncode == 0 and host_entitlements.returncode == 0, "fixture entitlements could not be inspected")
    try:
        host_policy = plistlib.loads(host_entitlements.stdout) if host_entitlements.stdout.strip() else {}
        service_policy = plistlib.loads(service_entitlements.stdout)
    except (ValueError, plistlib.InvalidFileException):
        raise BoundaryFixtureError("fixture entitlement output invalid") from None
    _require(service_policy == _ENTITLEMENTS and host_policy == {}, "fixture effective entitlements mismatched")
    return _verified_hash(xpc)


def _verified_hash(xpc: Path) -> str:
    codesign = "/usr/bin/codesign"
    signature = _run(codesign, "-d", "--verbose=4", str(xpc))
    hashes = re.findall(rb"^CDHash=([a-f0-9]{40})$", signature.stderr, re.MULTILINE)
    _require(signature.returncode == 0 and len(hashes) == 1, "fixture service pin could not be read")
    digest = hashes[0].decode("ascii")
    _require(digest != _ZERO_HASH, "fixture service pin invalid")
    # The codesign CLI uses a leading "=" for inline requirements (Apple TN3127).
    # NSXPCConnection.setCodeSigningRequirement uses the bare expression instead.
    _require(_run(codesign, "--verify", "--strict", "-R", f'=cdhash H"{digest}"', str(xpc)).returncode == 0, "exact static service pin failed")
    wrong = _run(codesign, "--verify", "--strict", "-R", f'=cdhash H"{_ZERO_HASH}"', str(xpc))
    _require(wrong.returncode == _REQUIREMENT_REFUSED, "wrong static service pin was not specifically refused")
    return digest


def _checks(host: Path, digest: str, root: Path, port: int, witnesses: tuple[socket.socket, socket.socket]) -> dict[str, str | bool]:
    permitted = _run(str(host), digest, str(port), "positive")
    write = root / "outside-write"
    parsed = _REPORT.fullmatch(permitted.stdout) if not permitted.returncode else None
    if parsed is None or parsed.groups()[:2] != (b"refused", b"refused") or write.exists() or write.is_symlink():
        return _result("launch or external denial not established")
    tcp, udp, own = parsed.groups()[2:]
    no_traffic = not select.select(witnesses, (), (), 0)[0]
    parity = {
        "loopback_tcp": tcp.decode("ascii"),
        "loopback_udp": udp.decode("ascii"),
        "witnesses_received_no_traffic": no_traffic,
        "loopback_denial": tcp == udp == b"refused" and no_traffic,
        "own_temp_write": own.decode("ascii"),
    }
    wrong = _run(str(host), _ZERO_HASH, str(port), "wrong-pin")
    if wrong.returncode or wrong.stdout != b"wrong exact service pin refused\n" or write.exists() or write.is_symlink():
        return _result("wrong service pin not proven refused", filesystem=True) | parity
    return _result("limited synthetic runtime passed", filesystem=True, wrong_pin=True) | parity


def _verify_loopback_witnesses(tcp: socket.socket, udp: socket.socket, port: int) -> None:
    endpoint = ("127.0.0.1", port)
    with socket.create_connection(endpoint, timeout=1) as client:
        client.sendall(b"A")
        tcp.settimeout(1)
        peer, _ = tcp.accept()
        with peer:
            peer.settimeout(1)
            _require(peer.recv(1) == b"A", "TCP loopback witness invalid")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.sendto(b"A", endpoint)
        udp.settimeout(1)
        _require(udp.recv(2) == b"A", "UDP loopback witness invalid")


def qualify_fixture() -> dict[str, str | bool]:
    if (
        sys.platform != "darwin"
        or platform.machine() != "arm64"
        or os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
    ):
        return _result("hosted Apple fixture only")
    tmp = os.environ.get("RUNNER_TEMP")
    if not tmp:
        return _result("no disposable runner directory")
    try:
        with TemporaryDirectory(prefix="AtlasBoundarySynthetic.", dir=Path(tmp).resolve(strict=True)) as created:
            root = Path(created)
            read = root / "outside-read"
            write = root / "outside-write"
            with read.open("xb") as seed:
                seed.write(b"synthetic fixture")
            read.chmod(0o600)
            with read.open("rb"):
                pass
            with write.open("xb"):
                pass
            write.unlink()
            if read.is_symlink() or write.exists() or write.is_symlink():
                return _result("invalid disposable witness")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                tcp.bind(("127.0.0.1", 0))
                port = int(tcp.getsockname()[1])
                tcp.listen(2)
                udp.bind(("127.0.0.1", port))
                _verify_loopback_witnesses(tcp, udp, port)
                return _checks(*_build_and_verify(root, port), root, port, (tcp, udp))
    except BoundaryFixtureError as failure:
        return _result(str(failure))
    except (OSError, ValueError, plistlib.InvalidFileException, subprocess.TimeoutExpired):
        return _result("synthetic runtime evidence unavailable")
