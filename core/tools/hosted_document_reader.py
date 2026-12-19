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
        service = FramedDocumentService(ReadinessGatedPipe((str(worker),)))
        try:
            extracted = extract_via_service(service, ".docx", docx([MARKER]))
        except (OSError, ValueError, ExtractionError):
            return "built; qualified standalone read did not complete"
        return "built; qualified standalone read matched" if extracted.text == MARKER else "built; output did not match"
