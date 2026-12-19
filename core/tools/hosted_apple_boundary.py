"""Disposable Apple CI fixture. No Atlas inputs, installed process, or production trust."""

from __future__ import annotations

import os
import platform
import plistlib
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "parser_boundary"
_ENTITLEMENTS = {"com.apple.security.app-sandbox": True}
_SERVICE_NAME = "org.atlas.fixture.parser-boundary"
_ZERO_HASH = "0" * 40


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


def _plist(path: Path, identifier: str, executable: str, bundle_type: str, **extras: object) -> None:
    data = {"CFBundleIdentifier": identifier, "CFBundleExecutable": executable, "CFBundlePackageType": bundle_type, "CFBundleVersion": "1"}
    path.write_bytes(plistlib.dumps(data | extras))


def _build_and_verify(root: Path) -> tuple[Path, str] | None:
    bundle = root / "FixtureHost.app"
    xpc = bundle / "Contents" / "XPCServices" / "FixtureProbe.xpc"
    host_binary = bundle / "Contents" / "MacOS" / "FixtureHost"
    service_binary = xpc / "Contents" / "MacOS" / "FixtureService"
    if plistlib.loads((_FIXTURE / "FixtureService.entitlements").read_bytes()) != _ENTITLEMENTS:
        return None
    for target, flags in ((host_binary, ()), (service_binary, ("-D", "FIXTURE_SERVICE"))):
        target.parent.mkdir(parents=True)
        if _run(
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
        ).returncode:
            return None
    _plist(bundle / "Contents" / "Info.plist", _SERVICE_NAME + "-host", "FixtureHost", "APPL")
    _plist(
        xpc / "Contents" / "Info.plist",
        _SERVICE_NAME,
        "FixtureService",
        "XPC!",
        XPCService={"ServiceType": "Application", "RunLoopType": "NSRunLoop"},
        FixtureSyntheticRoot=str(root),
    )
    digest = _sign_and_pin(bundle, xpc)
    return (host_binary, digest) if digest is not None else None


def _sign_and_pin(bundle: Path, xpc: Path) -> str | None:
    codesign = "/usr/bin/codesign"
    if (
        _run(codesign, "--force", "--sign", "-", "--timestamp=none", "--entitlements", str(_FIXTURE / "FixtureService.entitlements"), str(xpc)).returncode
        or _run(codesign, "--force", "--sign", "-", "--timestamp=none", str(bundle)).returncode
        or _run(codesign, "--verify", "--deep", "--strict", str(bundle)).returncode
    ):
        return None
    service_entitlements = _run(codesign, "-d", "--entitlements", ":-", str(xpc))
    host_entitlements = _run(codesign, "-d", "--entitlements", ":-", str(bundle))
    if service_entitlements.returncode or host_entitlements.returncode:
        return None
    host_policy = plistlib.loads(host_entitlements.stdout) if host_entitlements.stdout.strip() else {}
    if plistlib.loads(service_entitlements.stdout) != _ENTITLEMENTS or host_policy != {}:
        return None
    return _verified_hash(xpc)


def _verified_hash(xpc: Path) -> str | None:
    codesign = "/usr/bin/codesign"
    signature = _run(codesign, "-d", "--verbose=4", str(xpc))
    hashes = re.findall(rb"^CDHash=([a-f0-9]{40})$", signature.stderr, re.MULTILINE)
    if signature.returncode or len(hashes) != 1 or hashes[0].decode("ascii") == _ZERO_HASH:
        return None
    digest = hashes[0].decode("ascii")
    if _run(codesign, "--verify", "--strict", "-R", f'cdhash H"{digest}"', str(xpc)).returncode:
        return None
    if not _run(codesign, "--verify", "--strict", "-R", f'cdhash H"{_ZERO_HASH}"', str(xpc)).returncode:
        return None
    return digest


def _checks(host: Path, digest: str, root: Path) -> dict[str, str | bool]:
    permitted = _run(str(host), digest, "positive")
    write = root / "outside-write"
    if permitted.returncode or permitted.stdout != b"fixture marker; two external filesystem operations refused\n" or write.exists() or write.is_symlink():
        return _result("launch or external denial not established")
    wrong = _run(str(host), _ZERO_HASH, "wrong-pin")
    if wrong.returncode or wrong.stdout != b"wrong exact service pin refused\n" or write.exists() or write.is_symlink():
        return _result("wrong service pin not proven refused", filesystem=True)
    return _result("limited synthetic runtime passed", filesystem=True, wrong_pin=True)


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
            signed = _build_and_verify(root)
            if signed is None:
                return _result("synthetic signature or build not established")
            return _checks(*signed, root)
    except (OSError, ValueError, plistlib.InvalidFileException, subprocess.TimeoutExpired):
        return _result("synthetic runtime evidence unavailable")
