"""Hidden first-run setup for the website's Core link.

`run` is what the launcher calls. It:
* makes the website's key once (32 random bytes, mode 600, never overwritten);
* starts the Core with a random one-time code on its standard input, and waits for READY;
* enrols the website as owner once, and records that in a marker file;
* starts the website with the Core link, and stops the Core when the website stops.

The code is never printed or saved. If the Core cannot start, the website still runs: Health and Finance are not shown from exported files (no permission
check is possible there); Travel still works.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import select
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from atlas_core_link import WEBSITE_CLIENT, LinkError, load_owner_key
from atlas_host_recovery_web import HostStartRefused, observe

READY_TIMEOUT_SECONDS = 60.0
EXIT_STATUS_WAIT_SECONDS = 0.1  # bounded wait for an exited child's status, not another launch
MAX_STARTUP_BYTES = 4096  # the Core's startup output is one short line
ENROLLED_MARKER = "website.enrolled"
PRIVATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)


def write_owner_key(path: Path) -> bool:
    """Make the website's key if there is none; True when one was written. An existing key is kept; a link in its place is refused."""
    if path.is_symlink():
        raise FileExistsError("The website key path is a link; it is refused.")
    try:
        descriptor = os.open(path, PRIVATE, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(secrets.token_bytes(32))
    return True


def _stop(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _ready(fd: int, deadline: float) -> bool:
    """True once a complete line 'READY' arrives before the deadline. A partial line never blocks: bytes are read only when select says so."""
    buffer = b""
    while (remaining := deadline - time.monotonic()) > 0:
        if not select.select([fd], [], [], remaining)[0]:
            return False
        chunk = os.read(fd, 1024)
        if not chunk or len(buffer) + len(chunk) > MAX_STARTUP_BYTES:
            return False
        buffer += chunk
        if any(line.strip() == b"READY" for line in buffer.split(b"\n")[:-1]):
            return True
    return False


def start_core(command: list[str], timeout: float = READY_TIMEOUT_SECONDS) -> tuple[subprocess.Popen, str]:
    """Start the Core and give it a one-time code. Returns (process, code). If READY does not come in time, the Core is stopped."""
    code = secrets.token_urlsafe(24)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)  # noqa: S603 - fixed command
    try:
        process.stdin.write(code + "\n")
        process.stdin.close()
    except OSError:
        _stop(process)
        raise LinkError("The Core did not start.") from None
    deadline = time.monotonic() + timeout
    if not _ready(process.stdout.fileno(), deadline):
        exit_code = process.poll()
        if exit_code is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                exit_code = process.wait(timeout=EXIT_STATUS_WAIT_SECONDS)
        # The child's actual exit status must be read before stopping an unready child.
        timed_out = exit_code is None and time.monotonic() >= deadline
        _stop(process)
        raise HostStartRefused(exit_code, timed_out=timed_out)
    return process, code


def _client(socket_path: Path, key_path: Path, client_factory: Callable[..., Any] | None) -> Any:
    from atlas_client import AtlasClient  # the Core's client, shipped with the Core

    return (client_factory or AtlasClient)(str(socket_path), load_owner_key(key_path), WEBSITE_CLIENT)


def enrol_once(socket_path: Path, key_path: Path, code: str, client_factory: Callable[..., Any] | None = None) -> None:
    """Enrol the website as owner, unless the key is already the owner (a crash after enrolment): an owner-only read tells which."""
    from atlas_client import ClientError

    client = _client(socket_path, key_path, client_factory)
    try:
        client.get("/v1/consent")  # succeeds only for the enrolled owner
        return
    except ClientError:
        pass
    client.enrol_self(bootstrap_code=code)


def setup(command: list[str], socket_path: Path, key_path: Path, client_factory: Callable[..., Any] | None = None) -> subprocess.Popen:
    """Make the key, start the Core, and make sure the Core knows this website's key as owner. Returns the running Core.

    The Core is asked on every start (enrol_once reads with the owner-only call and enrols only when it is refused), so a Core that lost the website's
    record, or a key that changed, is enrolled again. The marker file is only a record of the first enrolment; it never skips the check."""
    write_owner_key(key_path)
    marker = key_path.with_name(ENROLLED_MARKER)
    process, code = start_core(command)
    try:
        enrol_once(socket_path, key_path, code, client_factory)
        if not marker.exists():
            os.close(os.open(marker, PRIVATE, 0o600))
    except FileExistsError:
        pass  # another run recorded it first
    except BaseException:
        _stop(process)
        raise
    return process


def _flag_value(website: list[str], flag: str) -> Path | None:
    """The folder that follows a flag in the website's arguments, or None when the flag is absent or has no value."""
    if flag not in website or website.index(flag) + 1 >= len(website):
        return None
    return Path(website[website.index(flag) + 1])


def core_command(python: str, data_dir: Path, socket_path: Path, documents: Path | None = None, photos: Path | None = None) -> list[str]:
    """Build the command that starts the Core, limited to the given data, socket and folders."""
    command = [python, "-m", "atlas_core.serve", "--data-dir", str(data_dir), "--socket", str(socket_path)]
    # the Core searches and indexes only these folders: the documents folder, and the photos folder (or the documents folder when none is set)
    if documents is not None:
        command += ["--documents-source", f"documents={documents}", "--photos-source", f"photos={photos or documents}"]
    return command


def _listening(socket_path: Path) -> bool:
    """True when a Core accepts connections on its socket now. A socket file left by a Core that has stopped does not count."""
    if not socket_path.is_socket():
        return False
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        try:
            probe.connect(str(socket_path))
        except OSError:
            return False
    return True


def run(python: str, core_data: Path, website: list[str]) -> int:
    """Start the Core, then the website with the Core link. The Core stops when the website stops."""
    core_data.mkdir(parents=True, exist_ok=True)
    socket_path, key_path = core_data / "core.sock", core_data / "website.key"
    documents = _flag_value(website, "--docs")
    photos = _flag_value(website, "--photos")
    core, link = None, []
    from atlas_client import ClientError  # the Core's client: a refused enrolment is the same fallback as a Core that did not start

    try:
        command = core_command(python, core_data, socket_path, documents, photos)
        # MAIL-09: the registered public Google desktop client ID (not a secret) lets the Core sign in to Gmail for answers about one message
        if gmail_client := os.environ.get("ATLAS_GMAIL_DESKTOP_CLIENT", "").strip():
            command += ["--gmail-desktop-client", gmail_client]
        if _listening(socket_path) and (core_data / ENROLLED_MARKER).exists():
            pass  # the launcher started this Core in the background and it is already enrolled: link to it, start nothing
        else:
            core = setup(command, socket_path, key_path)
        link = ["--core-socket", str(socket_path), "--core-key", str(key_path)]
    except HostStartRefused as refused:
        print(observe(None, refused.state).explanation, flush=True)
        print("The Core is not running; Health and Finance are not shown from exported files. Travel still works.", flush=True)
    except (LinkError, OSError, ClientError):
        print("The Core is not running; Health and Finance are not shown from exported files. Travel still works.", flush=True)
    try:
        return subprocess.call([python, "core/tools/atlas_web.py", *website, *link])  # noqa: S603 - fixed command
    finally:
        if core is not None:
            _stop(core)


def enrol_only(python: str, core_data: Path) -> int:
    """The set-up's first step: make the owner's key, start the Core once, have it accept the key, and stop. Nothing is read or indexed."""
    core_data.mkdir(parents=True, exist_ok=True, mode=0o700)
    socket_path, key_path = core_data / "core.sock", core_data / "website.key"
    if (core_data / ENROLLED_MARKER).exists() and key_path.exists():
        return 0
    from atlas_client import ClientError

    try:
        _stop(setup(core_command(python, core_data, socket_path), socket_path, key_path))
    except (LinkError, OSError, ClientError) as refused:
        print(refused, flush=True)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - run by the launcher on the owner's Mac
    import argparse

    parser = argparse.ArgumentParser(description="Start the Core (hidden setup) and the website together.")
    parser.add_argument("--core-data", required=True, type=Path)
    parser.add_argument("--enrol-only", action="store_true", help="make this Mac's owner once and stop; no website")
    parser.add_argument("website", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    if options.enrol_only:
        raise SystemExit(enrol_only(sys.executable, options.core_data))
    website = options.website[1:] if options.website[:1] == ["--"] else options.website
    raise SystemExit(run(sys.executable, options.core_data, website))
