"""Relocate the SQLCipher native dependency tree and check the app's Mach-O links."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

SYSTEM = ("/usr/lib/", "/System/Library/", "/Library/Apple/System/Library/")
DYLIB_COMMANDS = {"LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LOAD_UPWARD_DYLIB", "LC_LAZY_LOAD_DYLIB"}
MACH_MAGIC = {bytes.fromhex(n) for n in ("feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca")}


def load_commands(binary: Path) -> set[tuple[str, str]]:
    result = subprocess.run(["/usr/bin/otool", "-l", binary], check=True, stdout=subprocess.PIPE, text=True)  # noqa: S603 (locally built bundle)
    commands = set()
    command = ""
    for line in result.stdout.splitlines():
        field, _, value = line.strip().partition(" ")
        if field == "cmd":
            command = value
        elif (field == "name" and command in DYLIB_COMMANDS) or (field == "path" and command == "LC_RPATH"):
            commands.add((command, value.rsplit(" (offset ", 1)[0]))
    return commands


def edit(binary: Path, *changes: str) -> None:
    subprocess.run(["/usr/bin/install_name_tool", *changes, binary], check=True)  # noqa: S603 (locally built bundle)
    # Changes to load commands invalidate the original Mach-O signature.
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", binary], check=True)  # noqa: S603 (locally built bundle)


def remove_swift_build_paths(executable: Path, developer_dir: Path) -> None:
    # SwiftPM can add the selected Xcode's Swift libraries as a development fallback.
    # The bundle targets macOS 14+, where the Swift runtime comes from the OS.
    changes: list[str] = []
    for command, reference in sorted(load_commands(executable)):
        path = Path(reference)
        if command == "LC_RPATH" and path.parts[-4:] == ("usr", "lib", "swift", "macosx") and path.resolve().is_relative_to(developer_dir):
            changes.extend(("-delete_rpath", reference))
    if changes:
        edit(executable, *changes)


def embed(extension: Path, lib: Path, cellar: Path) -> None:
    """Copy only the installed libraries the SQLCipher extension links, including their dependencies."""
    sources: dict[Path, Path] = {}
    pending = [extension]
    while pending:
        binary = pending.pop()
        # Batch each binary's edits so install_name_tool only rewrites it once.
        changes: list[str] = []
        for command, reference in sorted(load_commands(binary)):
            if not reference.startswith("/") or reference.startswith(SYSTEM):
                continue
            source = Path(reference).resolve()
            if not source.is_relative_to(cellar):
                raise ValueError(f"{binary.name} has an unexpected build-machine link to {Path(reference).name}")
            if command == "LC_RPATH":
                changes.extend(("-delete_rpath", reference))
                continue
            target = lib / source.name
            if target not in sources:
                if target.exists() or target.is_symlink():
                    raise ValueError(f"a runtime file already uses the name {target.name}")
                shutil.copy2(source, target)
                target.chmod(target.stat().st_mode | stat.S_IWUSR)
                sources[target] = source
                pending.append(target)
            elif sources[target] != source:
                raise ValueError(f"two native libraries use the name {target.name}")
            changes.extend(("-change", reference, "@loader_path/" + os.path.relpath(target, binary.parent)))
        if binary in sources:
            changes.extend(("-id", "@rpath/" + binary.name))
        if changes:
            edit(binary, *changes)


def binaries(bundle: Path) -> Iterator[Path]:
    for path in bundle.rglob("*"):
        if path.is_symlink():
            if not path.resolve(strict=True).is_relative_to(bundle):
                raise ValueError(f"bundle symlink {path.name} points outside the app")
        elif path.is_file():
            with path.open("rb") as handle:
                if handle.read(4) in MACH_MAGIC:
                    yield path


def validate(bundle: Path) -> None:
    for binary in binaries(bundle):
        for command, reference in sorted(load_commands(binary)):
            if reference.startswith(SYSTEM):
                continue
            if command == "LC_RPATH" and reference in {"@loader_path", "@executable_path"}:
                continue
            if reference.startswith("@loader_path/"):
                target = (binary.parent / reference.removeprefix("@loader_path/")).resolve()
                if not target.is_relative_to(bundle) or (command != "LC_RPATH" and not target.is_file()):
                    raise ValueError(f"{binary.name} has an invalid bundle-relative link to {target.name}")
            elif not reference.startswith(("@rpath/", "@executable_path/")):
                raise ValueError(f"{binary.name} links outside the bundle and macOS: {Path(reference).name}")


def main(argv: list[str]) -> int:
    try:
        bundle, extension, cellar, developer_dir = (Path(arg).resolve(strict=True) for arg in argv)
        lib = bundle / "Contents/Resources/python/lib"
        if not extension.is_relative_to(lib) or not lib.is_dir():
            raise ValueError("the SQLCipher extension must be inside the app's Python runtime")
        embed(extension, lib, cellar)
        remove_swift_build_paths(bundle / "Contents/MacOS/Atlas", developer_dir)
        validate(bundle)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Native dependency check failed: {error}", file=sys.stderr)
        return 1
    print("The app bundle passed the native dependency check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
