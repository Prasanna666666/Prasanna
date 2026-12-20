#!/usr/bin/env python3
"""Build an inactive document-reader XPC candidate without modifying Atlas.app.

This is not release packaging. It never signs, installs, launches, or marks
the candidate qualified. The existing production gate continues to reject it.
"""

from __future__ import annotations

import argparse
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "app/NativeCandidates/AtlasDocumentReaderService"
)
TARGET = "arm64-apple-macosx15.0"
PYTHON_MINOR = "3.13"


class StageError(RuntimeError):
    """The candidate is incomplete or this host cannot build it."""


def _validate_runtime(runtime: Path) -> None:
    required = (
        runtime / f"include/python{PYTHON_MINOR}/Python.h",
        runtime / f"lib/libpython{PYTHON_MINOR}.dylib",
        runtime
        / f"lib/python{PYTHON_MINOR}/site-packages/atlas_core/document_service.py",
    )
    if not runtime.is_dir() or not all(path.is_file() for path in required):
        raise StageError(
            "The bundled Python headers, library or reader module are missing."
        )
    for path in runtime.rglob("*"):
        if path.is_symlink() and (
            path.readlink().is_absolute()
            or not path.resolve(strict=True).is_relative_to(runtime)
        ):
            raise StageError(
                "The source runtime contains an external or non-relocatable link."
            )


def _service_info() -> dict[str, object]:
    return {
        "CFBundleIdentifier": "invalid.atlas.document-reader",
        "CFBundleExecutable": "AtlasDocumentReaderService",
        "CFBundleName": "Atlas Document Reader Candidate",
        "CFBundlePackageType": "XPC!",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "15.0",
        "XPCService": {"ServiceType": "Application"},
        "AtlasDocumentReaderQualified": False,
    }


def _build_commands(contents: Path) -> tuple[list[str], list[str]]:
    runtime = contents / "Resources/python"
    return (
        [
            "/usr/bin/xcrun",
            "swiftc",
            "-target",
            TARGET,
            str(SOURCE / "main.swift"),
            "-o",
            str(contents / "MacOS/AtlasDocumentReaderService"),
        ],
        [
            "/usr/bin/xcrun",
            "clang",
            "-target",
            TARGET,
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(runtime / f"include/python{PYTHON_MINOR}"),
            str(SOURCE / "reader_boot.c"),
            "-L",
            str(runtime / "lib"),
            f"-lpython{PYTHON_MINOR}",
            "-Wl,-rpath,@loader_path/../Resources/python/lib",
            "-o",
            str(contents / "Helpers/AtlasReaderWorker"),
        ],
    )


def stage(runtime: Path, destination: Path) -> None:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise StageError(
            "Staging the reader candidate needs Xcode on an Apple-silicon Mac."
        )
    runtime = runtime.resolve(strict=True)
    if destination.suffix != ".xpc" or destination.parent.resolve(
        strict=True
    ).is_relative_to(runtime):
        raise StageError("Choose a new .xpc output outside the Python runtime.")
    _validate_runtime(runtime)
    destination.mkdir(exist_ok=False)
    try:
        contents = destination / "Contents"
        for folder in ("MacOS", "Helpers", "Resources"):
            (contents / folder).mkdir(parents=True)
        shutil.copytree(runtime, contents / "Resources/python", symlinks=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps(_service_info()))
        for command in _build_commands(contents):
            subprocess.run(
                command, check=True, timeout=180, env={"PATH": "/usr/bin:/bin"}
            )  # noqa: S603 - fixed Xcode invocations
    except BaseException:
        shutil.rmtree(destination)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "runtime",
        type=Path,
        help="Local bundled Python runtime containing the candidate reader module",
    )
    parser.add_argument(
        "output",
        type=Path,
        help="New .xpc folder to stage; existing paths are rejected",
    )
    args = parser.parse_args()
    try:
        stage(args.runtime, args.output)
    except (OSError, StageError, RuntimeError, subprocess.SubprocessError):
        print(
            "Reader candidate could not be staged. Use a configured Apple-silicon build host and local runtime.",
            file=sys.stderr,
        )
        return 2
    print("Staged an unsigned, inactive reader candidate. It is not an installer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
