"""Relocate the SQLCipher native dependency tree and check the app's Mach-O links."""

from __future__ import annotations

import os
import plistlib
import shutil
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

SYSTEM = ("/usr/lib/", "/System/Library/", "/Library/Apple/System/Library/")
DYLIB_COMMANDS = {
    "LC_LOAD_DYLIB",
    "LC_LOAD_WEAK_DYLIB",
    "LC_REEXPORT_DYLIB",
    "LC_LOAD_UPWARD_DYLIB",
    "LC_LAZY_LOAD_DYLIB",
}
VERSION_FIELDS = {"LC_BUILD_VERSION": "minos", "LC_VERSION_MIN_MACOSX": "version"}
MACH_MAGIC = {
    bytes.fromhex(n)
    for n in (
        "feedface",
        "cefaedfe",
        "feedfacf",
        "cffaedfe",
        "cafebabe",
        "bebafeca",
        "cafebabf",
        "bfbafeca",
    )
}
SWIFT_BUILD_PATHS = {
    ("usr", "lib", "swift", "macosx"),
    ("usr", "lib", "swift-6.2", "macosx"),
}


def load_commands(binary: Path) -> set[tuple[str, str]]:
    result = subprocess.run(
        ["/usr/bin/otool", "-l", binary], check=True, stdout=subprocess.PIPE, text=True
    )  # noqa: S603 (locally built bundle)
    commands = set()
    command = ""
    for line in result.stdout.splitlines():
        field, _, value = line.strip().partition(" ")
        if field == "cmd":
            command = value
        elif (field == "name" and command in DYLIB_COMMANDS) or (
            field == "path" and command == "LC_RPATH"
        ):
            commands.add((command, value.rsplit(" (offset ", 1)[0]))
        elif field == VERSION_FIELDS.get(command):
            commands.add((command, value))
    return commands


def edit(binary: Path, *changes: str) -> None:
    subprocess.run(["/usr/bin/install_name_tool", *changes, binary], check=True)  # noqa: S603 (locally built bundle)
    # Changes to load commands invalidate the original Mach-O signature.
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", binary], check=True)  # noqa: S603 (locally built bundle)


def relocate_swift_build_paths(executable: Path, developer_dir: Path) -> None:
    # macOS supplies the Swift runtime. SwiftPM also adds Xcode's Span back-deployment library path for targets below macOS 26.
    commands = load_commands(executable)
    frameworks = executable.parent.parent / "Frameworks"
    framework_path = "@loader_path/../Frameworks"
    has_framework_path = ("LC_RPATH", framework_path) in commands
    dylibs = [
        Path(reference.removeprefix("@rpath/"))
        for command, reference in commands
        if command in DYLIB_COMMANDS and reference.startswith("@rpath/")
    ]
    changes: list[str] = []
    for command, reference in sorted(commands):
        path = Path(reference)
        if (
            command != "LC_RPATH"
            or path.parts[-4:] not in SWIFT_BUILD_PATHS
            or not path.resolve().is_relative_to(developer_dir)
        ):
            continue
        compatibility_libraries = []
        if path.parent.name == "swift-6.2":
            compatibility_libraries = [
                name for name in sorted(dylibs) if (path / name).is_file()
            ]
        for name in compatibility_libraries:
            source = (path / name).resolve()
            if not source.is_relative_to(path.resolve()) or len(name.parts) != 1:
                raise ValueError(f"invalid Swift compatibility library: {name.name}")
            frameworks.mkdir(exist_ok=True)
            shutil.copy2(source, frameworks / name)
        if compatibility_libraries and not has_framework_path:
            changes.extend(("-rpath", reference, framework_path))
            has_framework_path = True
        else:
            changes.extend(("-delete_rpath", reference))
    if changes:
        edit(executable, *changes)


def relocate_swift_executables(bundle: Path, developer_dir: Path) -> None:
    """Apply the same relocation to the UI and the separately launched OCR helper."""
    for name in ("Atlas", "AtlasDocumentOCR"):
        executable = bundle / "Contents/MacOS" / name
        if not executable.is_file() or executable.is_symlink():
            raise ValueError(f"the app bundle is missing the built {name} executable")
        relocate_swift_build_paths(executable, developer_dir)


def embed(extension: Path, lib: Path, library_root: Path) -> None:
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
            if not source.is_relative_to(library_root):
                raise ValueError(
                    f"{binary.name} has an unexpected build-machine link to {Path(reference).name}"
                )
            if command == "LC_RPATH":
                changes.extend(("-delete_rpath", reference))
                continue
            target = lib / source.name
            if target not in sources:
                if target.exists() or target.is_symlink():
                    raise ValueError(
                        f"a runtime file already uses the name {target.name}"
                    )
                shutil.copy2(source, target)
                target.chmod(target.stat().st_mode | stat.S_IWUSR)
                sources[target] = source
                pending.append(target)
            elif sources[target] != source:
                raise ValueError(f"two native libraries use the name {target.name}")
            changes.extend(
                (
                    "-change",
                    reference,
                    "@loader_path/" + os.path.relpath(target, binary.parent),
                )
            )
        if binary in sources:
            changes.extend(("-id", "@rpath/" + binary.name))
        if changes:
            edit(binary, *changes)


def require_sqlcipher_link(extension: Path, library: Path) -> None:
    expected = library.resolve(strict=True)
    if not any(
        command in DYLIB_COMMANDS
        and link.startswith("/")
        and Path(link).resolve() == expected
        for command, link in load_commands(extension)
    ):
        raise ValueError(
            "the Python binding does not link to the SQLCipher library built for Atlas"
        )


def binaries(bundle: Path) -> Iterator[Path]:
    for path in bundle.rglob("*"):
        if path.is_symlink():
            if not path.resolve(strict=True).is_relative_to(bundle):
                raise ValueError(f"bundle symlink {path.name} points outside the app")
        elif path.is_file():
            with path.open("rb") as handle:
                if handle.read(4) in MACH_MAGIC:
                    yield path


def macos_version(value: str) -> tuple[int, ...]:
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (3 - len(parts))


def validate(bundle: Path, minimum_macos: str) -> None:
    minimum = macos_version(minimum_macos)
    for binary in binaries(bundle):
        for command, reference in sorted(load_commands(binary)):
            if command in VERSION_FIELDS:
                if macos_version(reference) > minimum:
                    raise ValueError(
                        f"{binary.name} requires macOS {reference}, above the app's macOS {minimum_macos} minimum"
                    )
                continue
            if reference.startswith(SYSTEM):
                continue
            if command == "LC_RPATH" and reference in {
                "@loader_path",
                "@executable_path",
            }:
                continue
            if reference.startswith("@loader_path/"):
                target = (
                    binary.parent / reference.removeprefix("@loader_path/")
                ).resolve()
                if not target.is_relative_to(bundle) or (
                    command != "LC_RPATH" and not target.is_file()
                ):
                    raise ValueError(
                        f"{binary.name} has an invalid bundle-relative link to {target.name}"
                    )
            elif not reference.startswith(("@rpath/", "@executable_path/")):
                raise ValueError(
                    f"{binary.name} has an external {command} reference: {reference!r}"
                )


def main(argv: list[str]) -> int:
    try:
        bundle, extension, library_root, developer_dir = (
            Path(arg).resolve(strict=True) for arg in argv
        )
        lib = bundle / "Contents/Resources/python/lib"
        if not extension.is_relative_to(lib) or not lib.is_dir():
            raise ValueError(
                "the SQLCipher extension must be inside the app's Python runtime"
            )
        with (bundle / "Contents/Info.plist").open("rb") as handle:
            minimum_macos = plistlib.load(handle).get("LSMinimumSystemVersion")
        if not isinstance(minimum_macos, str) or not minimum_macos:
            raise ValueError("the app bundle has no minimum macOS version")
        require_sqlcipher_link(extension, library_root / "lib/libsqlcipher.dylib")
        embed(extension, lib, library_root)
        relocate_swift_executables(bundle, developer_dir)
        validate(bundle, minimum_macos)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Native dependency check failed: {error}", file=sys.stderr)
        return 1
    print("The app bundle passed the native dependency check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
