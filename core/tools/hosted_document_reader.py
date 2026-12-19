"""One disposable Mac build and standalone reader probe. Never signs a production app."""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from atlas_core.document_formats import ExtractionError
from atlas_core.document_service import FramedDocumentService, ReadinessGatedPipe, extract_via_service

ROOT = Path(__file__).resolve().parents[2]
MARKER = "Atlas synthetic reader candidate."


def _step(command: list[str], *, timeout: float = 180, compiler_summary: bool = False) -> bool:
    try:
        result = subprocess.run(  # noqa: S603 - checked-in source and public pinned toolchain
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE if compiler_summary else subprocess.DEVNULL,
            timeout=timeout,
            check=False,
            env={"PATH": "/usr/bin:/bin", "TMPDIR": os.environ.get("TMPDIR", "/private/tmp")},
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode and compiler_summary:
        # Fixed source on a disposable runner. Emit compiler messages, not build paths or environment.
        lines = (result.stderr or b"").decode(errors="replace").splitlines()
        for line in [line for line in lines if ": error: " in line][:4]:
            print("Reader compiler: " + line.split(": error: ", 1)[1][:240], flush=True)
    return result.returncode == 0


# Fixed public labels for a no-input process. Never emit raw stderr, paths, or
# document contents. A successful empty probe does not qualify the next process:
# the synthetic document still goes through its own readiness gate.
_EMPTY_READY = 45
_STARTUP_STATUS = {
    31: "worker arguments rejected",
    32: "bundle location rejected",
    33: "native temp lookup failed",
    34: "embedded Python initialization failed",
    35: "bundled import path unavailable",
    41: "baseline OS restrictions not established",
    42: "service temp location not established",
    43: "service temp write not denied",
    44: "worker resource limits not established",
}


def _empty_startup(worker: Path) -> str | None:
    try:
        result = subprocess.run(  # noqa: S603 - fixed candidate binary, no shell or file input
            [str(worker)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
            env={"PYTHONPATH": "", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
            cwd="/",
            start_new_session=True,
        )
    except subprocess.TimeoutExpired:
        return "empty startup timed out"
    except OSError:
        return "worker did not launch"
    if result.returncode == _EMPTY_READY:
        return None
    if result.returncode < 0:
        return "worker terminated before confirmed readiness"
    return _STARTUP_STATUS.get(result.returncode, "worker exited without confirmed readiness")


def probe() -> str:
    if sys.platform != "darwin" or platform.machine() != "arm64" or os.environ.get("GITHUB_ACTIONS") != "true":
        return "host not authorized"
    # The only payload ever opened is generated in memory from fixed synthetic words.
    from synthetic_files import docx

    with TemporaryDirectory(prefix="atlas-reader-candidate-") as directory:
        root = Path(directory)
        runtime = root / "python"
        bundle = root / "candidate.xpc"
        interpreter = runtime / "bin/python3"
        worker = bundle / "Contents/Helpers/AtlasReaderWorker"
        entitlements = ROOT / "app/NativeCandidates/AtlasDocumentReaderService/service.entitlements"
        # This is deliberately the standalone test entitlement, not an installed
        # service's inherited child signature. No Developer ID claims are made.
        steps = (
            (["/bin/bash", str(ROOT / "scripts/install_mac_python.sh"), str(runtime)], 185, "pinned runtime unavailable"),
            ([str(interpreter), "-I", "-B", "-m", "pip", "install", "--quiet", str(ROOT / "kit"), str(ROOT / "core")], 120, "reader dependencies unavailable"),
            ([sys.executable, "-I", "-B", str(ROOT / "scripts/stage_document_reader_candidate.py"), str(runtime), str(bundle)], 180, "candidate build failed"),
            (["/usr/bin/codesign", "--force", "--sign", "-", "--entitlements", str(entitlements), str(worker)], 20, "synthetic worker signing failed"),
            (["/usr/bin/codesign", "--verify", "--strict", str(worker)], 20, "synthetic worker signature failed verification"),
        )
        for command, timeout, failure in steps:
            if not _step(command, timeout=timeout, compiler_summary=(failure == "candidate build failed")):
                return failure
        if (startup_failure := _empty_startup(worker)) is not None:
            return f"built; {startup_failure}"
        service = FramedDocumentService(ReadinessGatedPipe((str(worker),)))
        try:
            extracted = extract_via_service(service, ".docx", docx([MARKER]))
        except (OSError, ValueError, ExtractionError):
            return "built; empty startup qualified, but the standalone Word read did not complete"
        return "built; qualified standalone read matched" if extracted.text == MARKER else "built; output did not match"
