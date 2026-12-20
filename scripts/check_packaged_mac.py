"""Exercise first-owner enrolment and restart in a packaged Atlas build on a clean runner."""

from __future__ import annotations

import hashlib
import json
import math
import os
import plistlib
import re
import signal
import stat
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")
_BUNDLE_MEMBER_LIMIT = 100_000
_LINK_HOP_LIMIT = 40
_LINK_TEXT_LIMIT = 4096


class LaunchCheckError(RuntimeError):
    pass


def launch_environment() -> dict[str, str]:
    overrides = {"ATLAS_CI_PYTHON", "ATLAS_CONTRACTS_DIR", "PYTHONHOME", "PYTHONPATH"}
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in overrides and not key.startswith("DYLD_")
    }
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def _bundle_walk_error(_error: OSError) -> None:
    raise LaunchCheckError(
        "The app bundle could not be inspected without following links."
    )


def _bundle_members(
    bundle: Path,
) -> tuple[set[tuple[str, ...]], set[tuple[str, ...]], dict[tuple[str, ...], str]]:
    if bundle.is_symlink() or not bundle.is_dir():
        raise LaunchCheckError("The app bundle must be a real directory.")
    folders: set[tuple[str, ...]] = {()}
    files: set[tuple[str, ...]] = set()
    links: dict[tuple[str, ...], str] = {}
    aliases: dict[tuple[int, int], tuple[int, int]] = {}
    for prefix, subfolders, names, descriptor in os.fwalk(
        bundle, follow_symlinks=False, onerror=_bundle_walk_error
    ):
        root = Path(prefix).relative_to(bundle).parts
        for name in (*subfolders, *names):
            key = (*root, name)
            info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            mode = info.st_mode
            if stat.S_ISDIR(mode):
                folders.add(key)
            elif stat.S_ISREG(mode):
                files.add(key)
                if info.st_nlink > 1:
                    identity = (info.st_dev, info.st_ino)
                    seen, expected = aliases.get(identity, (0, info.st_nlink))
                    if expected != info.st_nlink:
                        raise LaunchCheckError(
                            "An app bundle file changed while verifying its links."
                        )
                    aliases[identity] = (seen + 1, expected)
            elif stat.S_ISLNK(mode):
                links[key] = os.readlink(name, dir_fd=descriptor)
            else:
                raise LaunchCheckError(
                    "The app bundle contains a file type that cannot be shipped."
                )
            if len(folders) + len(files) + len(links) > _BUNDLE_MEMBER_LIMIT:
                raise LaunchCheckError("The app bundle has too many members to verify.")
    if any(seen != expected for seen, expected in aliases.values()):
        raise LaunchCheckError(
            "An app bundle file also links to a location outside the bundle."
        )
    return folders, files, links


def _check_link(
    key: tuple[str, ...],
    folders: set[tuple[str, ...]],
    files: set[tuple[str, ...]],
    links: dict[tuple[str, ...], str],
) -> None:
    stack = list(key[:-1])
    pending = deque([key[-1]])
    traversed = 0
    while pending:
        part = pending.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            if not stack:
                raise LaunchCheckError("An app bundle link points outside the bundle.")
            stack.pop()
            continue
        here = (*stack, part)
        if here in links:
            target = links[here]
            traversed += 1
            if (
                not target
                or target.startswith("/")
                or len(target) > _LINK_TEXT_LIMIT
                or traversed > _LINK_HOP_LIMIT
            ):
                raise LaunchCheckError(
                    "An app bundle link cannot be used after moving the app."
                )
            pending.extendleft(reversed(target.split("/")))
        elif here in folders or (here in files and not pending):
            stack.append(part)
        else:
            raise LaunchCheckError(
                "An app bundle link has no usable target in the bundle."
            )
    reached = tuple(stack)
    if reached in folders and key[: len(reached)] == reached:
        raise LaunchCheckError(
            "An app bundle directory link loops back to its own parent."
        )


def check_bundle_links(bundle: Path) -> None:
    """Resolve names from the no-follow inventory, never by opening a linked path."""
    folders, files, links = _bundle_members(bundle)
    for key in links:
        _check_link(key, folders, files, links)


def check_model_trust_resource(bundle: Path) -> None:
    resource = bundle / "Contents/Resources/AtlasModel"
    key = resource / "manifest.pub"
    if resource.is_symlink() or key.is_symlink():
        raise LaunchCheckError(
            "The model trust key must be pinned inside the app bundle."
        )
    if resource.exists() and (not key.is_file() or key.stat().st_size != 32):
        raise LaunchCheckError("The bundle has an invalid model public key.")


def check_release_ocr(bundle: Path) -> None:
    """A full release must actually read the fixed scan with its own sandboxed binary."""
    contents = bundle / "Contents"
    info = contents / "Info.plist"
    helper = contents / "MacOS/AtlasDocumentOCR"
    runtime = contents / "Resources/python"
    python = runtime / "bin/python3"
    if (
        contents.is_symlink()
        or info.is_symlink()
        or helper.is_symlink()
        or not helper.is_file()
        or not helper.resolve().is_relative_to(contents.resolve())
        or not os.access(helper, os.X_OK)
        or not runtime.resolve().is_relative_to(contents.resolve())
        or not python.is_file()
        or not python.resolve().is_relative_to(runtime.resolve())
    ):
        raise LaunchCheckError(
            "The complete release is missing its bundled document OCR runtime."
        )
    try:
        if info.stat().st_size > 64 * 1024:
            raise OSError
        with info.open("rb") as handle:
            manifest = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        raise LaunchCheckError(
            "The complete release is missing valid document OCR metadata."
        ) from None
    if (
        not isinstance(manifest, dict)
        or manifest.get("AtlasDocumentOCRQualified") is not True
    ):
        raise LaunchCheckError(
            "The bundled document OCR was not qualified; this is not a complete release."
        )
    command = [
        python,
        "-I",
        "-B",
        "-c",
        "import sys; from pathlib import Path; from atlas_core.document_worker import NativeDocumentOCR; "
        "NativeDocumentOCR(Path(sys.argv[1])).qualify()",
        helper.resolve(),
    ]
    try:
        subprocess.run(
            command,
            env=launch_environment(),
            check=True,
            timeout=35,  # noqa: S603 (locally built Atlas runtime)
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        raise LaunchCheckError(
            "The released app couldn’t read the fixed scan under its own sandbox."
        ) from None


def check_runtime(bundle: Path) -> None:
    check_bundle_links(bundle)
    try:
        with (bundle / "Contents/Info.plist").open("rb") as info:
            manifest = plistlib.load(info)
    except (OSError, ValueError, plistlib.InvalidFileException):
        raise LaunchCheckError(
            "The app bundle is missing a valid Info.plist."
        ) from None
    if (
        not isinstance(manifest, dict)
        or manifest.get("AtlasRequiresBundledCore") is not True
    ):
        raise LaunchCheckError("The app bundle does not require its own runtime.")
    check_model_trust_resource(bundle)
    runtime = bundle / "Contents/Resources/python"
    python = runtime / "bin/python3"
    if not os.access(python, os.X_OK) or not python.resolve().is_relative_to(
        runtime.resolve()
    ):
        raise LaunchCheckError(
            "The relocated bundle is missing its own Python executable."
        )
    check = """
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from io import BytesIO, StringIO
from pathlib import Path
from platform import machine
from runpy import run_path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from atlas_core.contracts import type_names
from atlas_core import document_worker
from atlas_core.document_formats import ExtractionError
from atlas_core.maintenance import run
import pypdf
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlcipher3 import dbapi2

assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve()
assert Path(sys.base_prefix).resolve() == Path(sys.prefix).resolve()
assert "TaskRecord" in type_names("1.0")
assert "EnrolRequest" in type_names("1.1")
assert Path(pypdf.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
with TemporaryDirectory(prefix="atlas-cipher-check-") as temporary:
    database = Path(temporary) / "probe.db"
    key = "PRAGMA key = 'synthetic package check'"
    with closing(dbapi2.connect(str(database))) as connection:
        connection.execute(key)
        assert connection.execute("PRAGMA cipher_version").fetchone()[0]
        provider = connection.execute("PRAGMA cipher_provider").fetchone()
        if provider != ("commoncrypto",):
            raise RuntimeError(f"Expected the CommonCrypto codec, got {provider!r}.")
        connection.execute("CREATE TABLE smoke (value INTEGER)")
        connection.execute("INSERT INTO smoke VALUES (1)")
        connection.commit()
    with database.open("rb") as handle:
        assert handle.read(16) != b"SQLite format 3\\x00"
    with closing(dbapi2.connect(str(database))) as connection:
        connection.execute(key)
        assert connection.execute("SELECT value FROM smoke").fetchone() == (1,)
print("Packaged CommonCrypto encryption round trip verified.", flush=True)
def unexpected_platform_access(*args):
    raise AssertionError("Offline export check attempted live platform access")

with TemporaryDirectory(prefix="atlas-legacy-check-") as legacy:
    root = Path(legacy)
    source = root / "legacy.sqlite"
    original = root / "old-note.txt"
    original.write_bytes(b"Synthetic legacy Atlas text")
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    with closing(sqlite3.connect(source)) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES (?, 'old parsed text', '')", (digest,))
        db.commit()
    unchanged = source.read_bytes()

    def maintenance(*args):
        output = StringIO()
        status = run(list(args), stdin=StringIO(), out=output, read_key=unexpected_platform_access,
                     write_keys=unexpected_platform_access, open_sink=unexpected_platform_access)
        assert status == 0
        return output.getvalue()

    report = json.loads(maintenance("inspect-legacy-migration", str(source)))
    assert report["known_tables"] == {"documents": 1} and not report["migration_performed"]
    checked = json.loads(maintenance("check-legacy-batch", str(source), "", str(original)))
    assert checked["ready"] and not checked["recovery_performed"]
    archive = root / "restored.zip"
    assert not archive.exists()
    maintenance("recover-legacy-batch", str(source), str(archive), "", checked["review_sha256"], str(original))
    with ZipFile(archive) as check:
        assert check.read("001-old-note.txt") == b"Synthetic legacy Atlas text"
    assert source.read_bytes() == unchanged
print("Packaged offline legacy recovery verified.", flush=True)
if machine() == "arm64":
    import mlx.core
    import mlx_lm

    for module in (mlx.core, mlx_lm):
        assert Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    print("Bundled Apple model libraries imported.", flush=True)
# A parser failure must still fail the bundle after the independent runtime proofs.
pdf = BytesIO()
writer = pypdf.PdfWriter()
page = writer.add_blank_page(width=144, height=144)
font = DictionaryObject({
    NameObject("/Type"): NameObject("/Font"),
    NameObject("/Subtype"): NameObject("/Type1"),
    NameObject("/BaseFont"): NameObject("/Helvetica"),
})
page[NameObject("/Resources")] = DictionaryObject({
    NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
})
content = DecodedStreamObject()
content.set_data(b"BT /F1 10 Tf 10 110 Td (Synthetic Atlas PDF) Tj ET")
page[NameObject("/Contents")] = content
scan = writer.add_blank_page(width=144, height=144)
graphics = DecodedStreamObject()
graphics.set_data(b"10 10 30 30 re f")
scan[NameObject("/Contents")] = graphics
writer.write(pdf)
try:
    found = document_worker.extract_binary(".pdf", pdf.getvalue())
except ExtractionError:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise
    roots, files, imports = document_worker._runtime_paths()
    prefix = document_worker.sandbox.document_launch_prefix(roots, files, sys.executable)
    sentinel = (
        "print('interpreter', flush=True); from atlas_core import document_worker; "
        "print('imports', flush=True); document_worker.sandbox.install_network_deny(allow_unix=False); print('attested', flush=True)"
    )
    try:
        probe = subprocess.run(
            [*prefix, sys.executable, "-P", "-S", "-c", sentinel],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PYTHONPATH": os.pathsep.join(imports), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
            cwd="/",
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise AssertionError("Packaged parser startup probe unavailable.") from None
    phase = next((name for name in ("attested", "imports", "interpreter") if name.encode() in probe.stdout.splitlines()), "before interpreter")
    raise AssertionError(f"Packaged parser unavailable: startup probe {phase}; exit {probe.returncode}.") from None
assert len(found.pages) == 2 and found.review_pages == (2,)
assert found.text[slice(*found.blocks[0])] == "Synthetic Atlas PDF"
run_path(sys.argv[2])["check_attachment_fixture"](pdf.getvalue())
"""
    try:
        subprocess.run(
            [
                python,
                "-I",
                "-B",
                "-c",
                check,
                runtime,
                Path(__file__).with_name("check_packaged_mail.py"),
            ],
            env=launch_environment(),
            check=True,
            timeout=30,
        )  # noqa: S603 (locally built Atlas runtime)
    except (OSError, subprocess.SubprocessError):
        raise LaunchCheckError("The app bundle failed its runtime check.") from None


def wait_for(
    check: Callable[[], T | None],
    message: str,
    app: subprocess.Popen[bytes],
    *,
    timeout: float = 65,
) -> T:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.poll() is not None:
            raise LaunchCheckError("Atlas exited during the launch check.")
        result = check()
        if result is not None:
            return result
        time.sleep(0.1)
    raise LaunchCheckError(message)


def read_owner(registry: Path) -> tuple[str, str] | None:
    try:
        clients = json.loads(registry.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(clients, dict) or len(clients) != 1:
        raise LaunchCheckError("The fresh profile did not register exactly one client.")
    client_id, row = next(iter(clients.items()))
    if (
        not isinstance(row, dict)
        or row.get("owner") is not True
        or row.get("revoked") is not False
    ):
        raise LaunchCheckError("The registered client is not an active owner.")
    key = row.get("key")
    if not isinstance(key, str) or not key:
        raise LaunchCheckError("The registered owner is missing its public key.")
    return client_id, key


def signed_requests(ledger: Path, owner_id: str, *, after: float = 0.0) -> set[str]:
    try:
        rows = ledger.read_text(encoding="utf-8").split("\n")[:-1]
    except FileNotFoundError:
        return set()
    prefix = f"{owner_id}:"
    found = set()
    for row in rows:
        used_at, _, entry = row.partition(" ")
        if not entry.startswith(prefix):
            continue
        try:
            when = float(used_at)
        except ValueError:
            continue
        if math.isfinite(when) and when >= after:
            found.add(entry)
    return found


def core_pid(support: Path) -> int | None:
    socket = support / "run" / "core.sock"
    try:
        record = json.loads((support / "run" / "core.pid").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    pid = record.get("pid")
    if not isinstance(pid, int) or pid <= 1 or record.get("socket") != str(socket):
        raise LaunchCheckError("The Core did not record its launch correctly.")
    if not socket.is_socket():
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    return pid


def check_core_stopped(pid: int) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise LaunchCheckError("The Core outlived its app.")


def launch_command(executable: Path, *, launchservices: bool) -> list[str]:
    """Use macOS's normal application-open path for the release check, never the Mach-O directly."""
    if launchservices:
        return ["/usr/bin/open", "-n", "-W", str(executable.parents[2])]
    return [str(executable)]


def app_process(executable: Path, child_core: int | None = None) -> int | None:
    """Only select one process with the delivered binary path; never signal another copy of Atlas."""
    result = subprocess.run(
        ["/bin/ps", "-axo", "pid=,ppid=,uid=,comm="],  # noqa: S603 - fixed system executable
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    expected = executable.resolve()
    rows = []
    parent = None
    for line in result.stdout.splitlines():
        parts = line.strip().split(maxsplit=3)
        if len(parts) != 4:
            continue
        try:
            pid, ppid, uid = map(int, parts[:3])
        except ValueError:
            continue
        if pid == child_core and uid == os.getuid():
            parent = ppid
        if (
            pid > 1
            and uid == os.getuid()
            and parts[3].startswith("/")
            and Path(parts[3]).resolve() == expected
        ):
            rows.append(pid)
    if child_core is not None:
        return parent if parent in rows else None
    return rows[0] if len(rows) == 1 else None


def clean_launchservices_profile(support: Path) -> None:
    if sys.platform != "darwin":
        raise LaunchCheckError("LaunchServices verification needs macOS.")
    if support.exists() or support.is_symlink():
        raise LaunchCheckError(
            "LaunchServices verification must use a clean, disposable Atlas user profile."
        )
    for service in ("atlas-owner-client", "atlas-owner-client-id"):
        check = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", service],  # noqa: S603 - fixed local Keychain metadata check
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        if (
            check.returncode != 44
        ):  # security reports 44 for no match; any other result is not evidence of a fresh profile
            raise LaunchCheckError(
                "LaunchServices verification requires a disposable Keychain with no Atlas owner identity."
            )


def _file_identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _model_header(path: Path, bound: int) -> tuple[bytes, tuple[int, ...]]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= bound:
            raise OSError("not a bounded model header")
        data = source.read(bound + 1)
        identity = _file_identity(before)
        if len(data) != before.st_size or identity != _file_identity(
            os.fstat(source.fileno())
        ):
            raise OSError("model header changed while reading")
    if identity != _file_identity(path.lstat()):
        raise OSError("model header was replaced")
    return data, identity


def _release_generation_snapshot(
    support: Path, bundle: Path
) -> tuple[tuple[int, ...], ...] | None:
    supplied = bundle / "Contents/Resources/AtlasModel/OfflinePack"
    installed = support / "core/models"
    try:
        folders = installed, supplied
        entries = [folder.lstat() for folder in folders]
        if any(not stat.S_ISDIR(entry.st_mode) for entry in entries):
            return None
        identities = [_file_identity(entry) for entry in entries]
        snapshot = identities.copy()
        for name, bound in (("manifest.json", 4 << 20), ("manifest.sig", 256)):
            left, right = (_model_header(folder / name, bound) for folder in folders)
            if left[0] != right[0]:
                return None
            snapshot.extend((left[1], right[1]))
        if identities != [_file_identity(folder.lstat()) for folder in folders]:
            return None
        return tuple(snapshot)
    except OSError:
        return None


def installed_release_generation(support: Path, bundle: Path) -> bool:
    """Only accept the exact signed generation activated in the disposable app profile."""
    return _release_generation_snapshot(support, bundle) is not None


def verify_installed_release_pack(support: Path, bundle: Path) -> None:
    """Rehash the installed weights, not just the shipped archive or the copied manifest."""
    resources = bundle / "Contents" / "Resources"
    python = resources / "python" / "bin" / "python3"
    installed = support / "core" / "models"
    public_key = resources / "AtlasModel" / "manifest.pub"
    candidate = _release_generation_snapshot(support, bundle)
    if candidate is None:
        raise LaunchCheckError(
            "The installed model manifest no longer matches the delivered bundle."
        )
    try:
        subprocess.run(  # noqa: S603 - fixed offline verifier from the already verified app bundle
            [
                str(python),
                "-I",
                "-B",
                "-m",
                "atlas_core.maintenance",
                "verify-release-model-pack",
                str(installed),
                str(public_key),
            ],
            env=launch_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=900,
        )
    except (OSError, subprocess.SubprocessError):
        raise LaunchCheckError(
            "The installed model files failed the delivered bundle’s digest checks."
        ) from None
    if _release_generation_snapshot(support, bundle) != candidate:
        raise LaunchCheckError("The installed model changed during read-back.")


def confirmed_activation(
    support: Path, bundle: Path, executable: Path, actual_app: int | None
) -> tuple[int, float] | None:
    """Only prove the process and nonce window that followed the installed release generation."""
    if actual_app is None or not installed_release_generation(support, bundle):
        return None
    model = support / "core/models"
    record = support / "run/core.pid"
    try:
        # Bind the timestamp to the process record we actually used, even if a Core is restarting.
        installed_at = max(
            (model / name).stat().st_mtime_ns
            for name in ("manifest.json", "manifest.sig")
        )
        before = record.stat()
        if before.st_mtime_ns < installed_at:
            return None
        current = core_pid(support)
        if current is None or app_process(executable, current) != actual_app:
            return None
        after = record.stat()
        if (before.st_dev, before.st_ino, before.st_mtime_ns) != (
            after.st_dev,
            after.st_ino,
            after.st_mtime_ns,
        ):
            return None
        return current, after.st_mtime
    except FileNotFoundError:
        return None  # the post-install Core hasn't written its process record yet


def _verify_started(
    app: subprocess.Popen[bytes],
    executable: Path,
    support: Path,
    owner_id: str,
    old_requests: set[str],
    pid: int,
    actual_app: int | None,
) -> int:
    opened_at = 0.0
    bundle = executable.parents[2]
    if actual_app is not None:
        # Count only signatures accepted by the Core that started after the
        # app activated the exact, signed offline generation.
        pid, opened_at = wait_for(
            lambda: confirmed_activation(support, bundle, executable, actual_app),
            "The packaged app did not activate its shipped offline model and start a fresh Core.",
            app,
            timeout=900,
        )
    ledger = support / "core" / "clients.nonces"
    wait_for(
        lambda: (
            signed_requests(ledger, owner_id, after=opened_at) - old_requests or None
        ),
        "The packaged app did not authenticate with its enrolled owner after launch.",
        app,
    )
    if actual_app is not None:
        verify_installed_release_pack(support, bundle)
        if confirmed_activation(support, bundle, executable, actual_app) != (
            pid,
            opened_at,
        ):
            raise LaunchCheckError(
                "The Atlas process or model changed while verifying the installed files."
            )
    return pid


def launch(
    executable: Path,
    support: Path,
    log: Path,
    previous: tuple[tuple[str, str], set[str], int] | None = None,
    screenshot: Path | None = None,
    *,
    launchservices: bool = False,
) -> tuple[tuple[str, str], set[str], int]:
    registry = support / "core" / "clients.json"
    ledger = registry.with_suffix(".nonces")
    executable = executable.resolve()
    actual_app = None
    if launchservices and app_process(executable) is not None:
        raise LaunchCheckError("The extracted application is already running.")
    with (
        log.open("ab") as output,
        subprocess.Popen(
            launch_command(executable, launchservices=launchservices),
            env=launch_environment(),
            stdout=output,
            stderr=subprocess.STDOUT,
        ) as app,  # noqa: S603 (fixed system opener or locally built Atlas app)
    ):
        try:
            pid = wait_for(
                lambda: core_pid(support),
                "The packaged app did not start its Core.",
                app,
            )
            if launchservices:
                actual_app = wait_for(
                    lambda: app_process(executable, pid),
                    "Core was not started by the extracted app.",
                    app,
                )
            owner = wait_for(
                lambda: read_owner(registry),
                "The packaged app did not enrol its first owner.",
                app,
            )
            old_requests: set[str] = set()
            if previous is not None:
                previous_owner, old_requests, previous_pid = previous
                if owner != previous_owner or pid == previous_pid:
                    raise LaunchCheckError(
                        "Relaunch did not preserve the owner and start a fresh Core."
                    )
            pid = _verify_started(
                app, executable, support, owner[0], old_requests, pid, actual_app
            )
            if previous is not None and pid == previous[2]:
                raise LaunchCheckError(
                    "The activated Core on relaunch is not a fresh process."
                )
            if screenshot is not None:
                try:
                    subprocess.run(
                        ["/usr/sbin/screencapture", "-x", str(screenshot)],
                        check=False,
                        timeout=10,
                    )  # noqa: S603 (fixed system executable)
                except (OSError, subprocess.TimeoutExpired):
                    print("Atlas launch screenshot is unavailable.")
        finally:
            if launchservices:
                target = (
                    actual_app
                    if actual_app is not None and app_process(executable) == actual_app
                    else app_process(executable)
                )
                if target is not None:
                    try:
                        os.kill(target, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            elif app.poll() is None:
                app.terminate()
            try:
                app.wait(timeout=25)
            except subprocess.TimeoutExpired:
                if (
                    launchservices
                    and target is not None
                    and app_process(executable) == target
                ):
                    try:
                        os.kill(target, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                app.kill()
                app.wait()
                raise LaunchCheckError(
                    "The packaged app did not quit in time."
                ) from None
    check_core_stopped(pid)
    # Capture the entire first run after it has stopped. A late nonce from that run cannot satisfy relaunch.
    return owner, signed_requests(ledger, owner[0]), pid


def check_notary_receipt(receipt: Path) -> None:
    try:
        with receipt.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError
        result = json.loads(raw)
    except (OSError, ValueError):
        raise LaunchCheckError(
            "Apple notarization returned no valid acceptance receipt."
        ) from None
    submission = result.get("id") if isinstance(result, dict) else None
    if (
        not isinstance(submission, str)
        or re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", submission
        )
        is None
    ):
        raise LaunchCheckError(
            "Apple notarization returned no valid acceptance receipt."
        )
    if result.get("status") != "Accepted":
        raise LaunchCheckError("Apple did not accept this notarization submission.")


def _archive_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def publish_verified_archive(
    source: Path, destination: Path, expected_sha: str, expected_bytes: int
) -> None:
    if re.fullmatch(r"[a-f0-9]{64}", expected_sha) is None or expected_bytes <= 0:
        raise LaunchCheckError(
            "The release archive has no valid pre-check fingerprint."
        )
    try:
        existing = destination.lstat()
    except FileNotFoundError:
        existing = None
    else:
        if not stat.S_ISREG(existing.st_mode):
            raise LaunchCheckError(
                "The release output is not a regular file. It was left unchanged."
            )
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with os.fdopen(os.open(source, flags), "rb") as stream:
        fd = stream.fileno()
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_size != expected_bytes
            or before.st_nlink != 1
        ):
            raise LaunchCheckError(
                "The verified release archive is no longer the checked regular file."
            )
        digest = hashlib.sha256()
        remaining = expected_bytes
        while remaining:
            block = stream.read(min(remaining, 1 << 20))
            if not block:
                raise LaunchCheckError(
                    "The release archive became shorter during its final check."
                )
            digest.update(block)
            remaining -= len(block)
        if digest.hexdigest() != expected_sha:
            raise LaunchCheckError(
                "The release archive changed after its delivery checks."
            )
        try:
            os.fsync(fd)
        except OSError:
            raise LaunchCheckError(
                "The verified release archive could not be flushed. The previous output was left unchanged."
            ) from None
        if _archive_identity(before) != _archive_identity(
            os.fstat(fd)
        ) or _archive_identity(before) != _archive_identity(source.lstat()):
            raise LaunchCheckError(
                "The release archive changed while the publisher checked it."
            )
        parent = os.open(
            destination.parent,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )
        try:
            folder = os.fstat(parent)
            # Preflight the output filesystem without moving either archive.
            try:
                os.fsync(parent)
            except OSError:
                raise LaunchCheckError(
                    "The release output folder could not be flushed. The previous output was left unchanged."
                ) from None
            visible_folder = destination.parent.lstat()
            if (visible_folder.st_dev, visible_folder.st_ino) != (
                folder.st_dev,
                folder.st_ino,
            ):
                raise LaunchCheckError(
                    "The release output folder changed before placement."
                )
            _place_verified_archive(
                source, destination.name, fd, before, parent, existing
            )
            try:
                os.fsync(parent)
            except OSError:
                raise LaunchCheckError(
                    "The checked archive was placed, but its final disk sync was not confirmed. No release receipt was issued."
                ) from None
            published = destination.lstat()
            if (
                not stat.S_ISREG(published.st_mode)
                or published.st_nlink != 1
                or (
                    published.st_dev,
                    published.st_ino,
                    published.st_size,
                    published.st_mtime_ns,
                )
                != (before.st_dev, before.st_ino, expected_bytes, before.st_mtime_ns)
            ):
                raise LaunchCheckError(
                    "The checked archive could not be confirmed at the requested output. No release receipt was issued."
                )
        finally:
            os.close(parent)


def _place_verified_archive(
    source: Path,
    name: str,
    archive_fd: int,
    verified: os.stat_result,
    parent: int,
    prior: os.stat_result | None,
) -> None:
    """Compare both leaves again after preflight, then place relative to pinned directories."""
    source_parent = os.open(
        source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    )
    try:
        try:
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            current = None
        if (current is None) != (prior is None) or (
            current is not None
            and prior is not None
            and _archive_identity(current) != _archive_identity(prior)
        ):
            raise LaunchCheckError(
                "The previous release output changed before placement; it was left unchanged."
            )
        expected = _archive_identity(verified)
        try:
            named = os.stat(source.name, dir_fd=source_parent, follow_symlinks=False)
        except FileNotFoundError:
            raise LaunchCheckError(
                "The checked archive disappeared before placement; the earlier output was left unchanged."
            ) from None
        if expected != _archive_identity(named) or expected != _archive_identity(
            os.fstat(archive_fd)
        ):
            raise LaunchCheckError(
                "The checked archive changed before placement; the earlier output was left unchanged."
            )
        os.replace(source.name, name, src_dir_fd=source_parent, dst_dir_fd=parent)
    finally:
        os.close(source_parent)


def strict_local_model_marker(bundle: Path, *, set_on_staged_copy: bool) -> None:
    """Bind the required worker profile into the code-signed Info.plist."""
    check_bundle_links(bundle)
    path = bundle / "Contents" / "Info.plist"
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise LaunchCheckError(
            "Atlas release information is missing or not a self-contained file."
        )
    with path.open("rb") as stream:
        props = plistlib.load(stream)
    if not isinstance(props, dict) or props.get("AtlasRequiresBundledCore") is not True:
        raise LaunchCheckError("Atlas production release requires a bundled Core.")
    if set_on_staged_copy:
        props["AtlasRequiresStrictLocalModel"] = True
        with path.open("wb") as stream:
            plistlib.dump(props, stream)
    elif props.get("AtlasRequiresStrictLocalModel") is not True:
        raise LaunchCheckError(
            "Atlas release does not require the default-deny local model profile."
        )


_RELEASE_MAIL_CLIENTS = (
    (
        "AtlasGmailDesktopClientID",
        "ATLAS_GMAIL_DESKTOP_CLIENT_ID",
        re.compile(r"[A-Za-z0-9_-]{1,140}\.apps\.googleusercontent\.com"),
    ),
    (
        "AtlasOutlookDesktopClientID",
        "ATLAS_OUTLOOK_DESKTOP_CLIENT_ID",
        re.compile(r"[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}"),
    ),
)


def check_release_mail_clients(bundle: Path, approved: dict[str, str]) -> None:
    """Bind the advertised read-only mail options to the release builder's approved public identifiers."""
    path = bundle / "Contents" / "Info.plist"
    if path.is_symlink() or not path.is_file():
        raise LaunchCheckError(
            "The release Mail configuration requires a real Info.plist."
        )
    try:
        with path.open("rb") as stream:
            props = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException) as exc:
        raise LaunchCheckError(
            "The release Mail configuration could not be read."
        ) from exc
    if not isinstance(props, dict):
        raise LaunchCheckError("The release Mail configuration could not be read.")
    valid = 0
    for field, argument, pattern in _RELEASE_MAIL_CLIENTS:
        expected = approved.get(argument, "")
        present = props.get(field)
        if (
            expected
            and isinstance(expected, str)
            and pattern.fullmatch(expected)
            and present == expected
        ):
            valid += 1
        elif expected or field in props:
            raise LaunchCheckError(
                "A packaged Mail client does not match the approved public configuration."
            )
    if not valid:
        raise LaunchCheckError(
            "The full release requires at least one approved read-only Mail client."
        )


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["--publish-verified-archive"]:
            source, destination, expected_sha, expected_bytes = argv[1:]
            publish_verified_archive(
                Path(source), Path(destination), expected_sha, int(expected_bytes)
            )
            return 0
        if argv[:1] == ["--accepted-notary-receipt"]:
            (receipt,) = argv[1:]
            check_notary_receipt(Path(receipt))
            return 0
        if argv == ["--require-clean-profile"]:
            clean_launchservices_profile(
                Path.home() / "Library" / "Application Support" / "Atlas"
            )
            return 0
        if argv[:1] == ["--bundle-links"]:
            (path,) = argv[1:]
            check_bundle_links(Path(path))
            return 0
        if argv[:1] in (
            ["--stage-strict-local-model"],
            ["--require-strict-local-model"],
        ):
            (path,) = argv[1:]
            strict_local_model_marker(
                Path(path), set_on_staged_copy=argv[0] == "--stage-strict-local-model"
            )
            return 0
        if argv[:1] == ["--require-mail-clients"]:
            (path,) = argv[1:]
            check_release_mail_clients(Path(path), dict(os.environ))
            return 0
        if argv[:1] == ["--release-ocr"]:
            (path,) = argv[1:]
            check_release_ocr(Path(path))
            return 0
        if argv[:1] == ["--runtime-only"]:
            (path,) = argv[1:]
            check_runtime(Path(path))
            print(
                "The app bundle loaded its own Python, contracts, PDF and Mail parsers, and SQLCipher."
            )
            return 0
        launchservices = argv[:1] == ["--launchservices"]
        if launchservices:
            bundle, log = map(Path, argv[1:])
            screenshot = None
        else:
            bundle, log, screenshot = map(Path, argv)
        support = Path.home() / "Library" / "Application Support" / "Atlas"
        if launchservices:
            clean_launchservices_profile(support)
        if support.exists() or support.is_symlink():
            raise LaunchCheckError(
                "The packaged launch check needs a clean Atlas profile."
            )
        check_runtime(bundle)
        print(
            "The relocated app loaded its own Python, contracts, PDF and Mail parsers, and SQLCipher."
        )
        executable = bundle / "Contents/MacOS/Atlas"
        first = launch(
            executable,
            support,
            log,
            screenshot=screenshot,
            launchservices=launchservices,
        )
        print(
            "The packaged app enrolled one owner, authenticated and stopped the Core on quit."
        )
        if launchservices:
            print(
                "The clean profile activated exactly the included signed offline model."
            )
        launch(executable, support, log, previous=first, launchservices=launchservices)
        print(
            "The packaged app restarted the Core and authenticated again with the same owner."
        )
        return 0
    except LaunchCheckError as error:
        print(error, file=sys.stderr)
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        print(
            "The packaged launch check could not read or start its test fixture.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
