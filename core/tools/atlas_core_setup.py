"""Hidden first-run setup for the website's Core link (owner decision 21 Dec 2026: keep the Keychain, one time; keep the first-run check hidden).

The launcher calls `setup` once, and then every start:
* makes the website's signing key (32 raw bytes, mode 600) if it does not exist;
* starts the Core as a child process, giving it a random one-time code on its private standard input;
* enrols the website as the owner with the same code, only when the key was just made;
* returns the running Core process, so the launcher can stop it when the website stops.

The code is never printed, logged or saved. The owner sees nothing except the macOS Keychain prompt, which the Core triggers.
"""

from __future__ import annotations

import os
import secrets
import select
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from atlas_core_link import WEBSITE_CLIENT, LinkError, load_owner_key

SEED_BYTES = 32
READY_TIMEOUT_SECONDS = 60.0
MAX_STARTUP_BYTES = 4096  # the Core's startup output is one short line; anything longer is refused


def new_code() -> str:
    return secrets.token_urlsafe(24)


def write_owner_key(path: Path) -> bool:
    """Create the website's key if it is missing. Returns True when a new key was written. Never overwrites a key."""
    if path.is_symlink():
        raise FileExistsError("The website key path is a link; it is refused.")
    if os.path.lexists(path):
        return False
    seed = secrets.token_bytes(SEED_BYTES)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(seed)
    return True


def _stop(process: subprocess.Popen) -> None:
    """Stop and reap a child that is not wanted any more; never leave it running or a zombie."""
    with suppress(OSError):
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            process.kill()
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)


def start_core(command: list[str], stdout_timeout: float = READY_TIMEOUT_SECONDS) -> tuple[subprocess.Popen, str]:
    """Start the Core with its one-time code on standard input. Returns (process, code). Raises if it does not report READY
    within the deadline, however silent it is; the child is stopped and reaped in that case."""
    code = new_code()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)  # noqa: S603 - the launcher's own fixed command
    assert process.stdin is not None and process.stdout is not None
    try:
        process.stdin.write(code + "\n")
        process.stdin.flush()
        process.stdin.close()
    except OSError:
        _stop(process)
        raise LinkError("The Core did not start.") from None
    deadline = time.monotonic() + stdout_timeout
    ready = False
    fd = process.stdout.fileno()
    buffer = b""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        readable, _, _ = select.select([fd], [], [], remaining)
        if not readable:
            break
        chunk = os.read(fd, 1024)  # raw bytes: a partial line without a newline never blocks the read, and is only judged when complete
        if not chunk:  # the child closed its output
            break
        buffer += chunk
        if len(buffer) > MAX_STARTUP_BYTES:
            break
        if any(line.strip() == b"READY" for line in buffer.split(b"\n")[:-1]):
            ready = True
            break
    if not ready:
        _stop(process)
        raise LinkError("The Core did not start.")
    return process, code


def already_enrolled(socket_path: Path, key_path: Path, client_factory: Callable[..., Any] | None = None) -> bool:
    """True if the website's key is already the enrolled owner: an owner-only signed read succeeds only for that owner."""
    from atlas_client import AtlasClient, ClientError  # the Core's client, shipped with the Core

    factory = client_factory or AtlasClient
    client = factory(str(socket_path), load_owner_key(key_path), WEBSITE_CLIENT)
    try:
        client.get("/v1/consent")
    except ClientError:
        return False
    return True


def enrol_website(socket_path: Path, key_path: Path, code: str, client_factory: Callable[..., Any] | None = None) -> None:
    """Enrol the website as the owner. Only for a key that was just written; an existing link is never re-enrolled."""
    from atlas_client import AtlasClient  # the Core's client, shipped with the Core

    factory = client_factory or AtlasClient
    client = factory(str(socket_path), load_owner_key(key_path), WEBSITE_CLIENT)
    client.enrol_self(bootstrap_code=code)


ENROLLED_MARKER = "website.enrolled"


def setup(command: list[str], socket_path: Path, key_path: Path, client_factory: Callable[..., Any] | None = None) -> subprocess.Popen | None:
    """Make the key once, start the Core, and enrol the website until it is enrolled. Enrolment is recorded in a marker written only
    after it succeeds, so a failed start or enrolment is retried on the next run with the same key. Returns the Core process."""
    write_owner_key(key_path)
    marker = key_path.with_name(ENROLLED_MARKER)
    process, code = start_core(command)
    if not marker.exists():
        try:
            # a crash after enrolment but before the marker: the owner already exists, so record it instead of enrolling again
            if not already_enrolled(socket_path, key_path, client_factory):
                enrol_website(socket_path, key_path, code, client_factory)
            descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.close(descriptor)
        except FileExistsError:
            pass  # another run recorded it first
        except BaseException:
            _stop(process)
            raise
    del code
    return process


def core_command(python: str, data_dir: Path, socket_path: Path, documents: Path | None = None) -> list[str]:
    command = [python, "-m", "atlas_core.serve", "--data-dir", str(data_dir), "--socket", str(socket_path)]
    if documents is not None:  # the documents source type is "documents" in the policy rules; the Core searches only this folder
        command += ["--documents-source", f"documents={documents}"]
    return command


def run(python: str, core_data: Path, website: list[str]) -> int:
    """Start the Core (hidden setup), then the website with the Core link. The Core stops when the website stops.
    If the Core cannot start, the website still runs on the exported files. Nothing here prints the code."""
    core_data.mkdir(parents=True, exist_ok=True)
    socket_path, key_path = core_data / "core.sock", core_data / "website.key"
    core = None
    link: list[str] = []
    try:
        at = website.index("--docs") + 1 if "--docs" in website else len(website)
        documents = Path(website[at]) if at < len(website) else None
        core = setup(core_command(python, core_data, socket_path, documents), socket_path, key_path)
        link = ["--core-socket", str(socket_path), "--core-key", str(key_path)]
    except (LinkError, OSError, FileExistsError):
        print("The Core is not running; Health and Finance show from your exported files.", flush=True)
    try:
        return subprocess.call([python, "core/tools/atlas_web.py", *website, *link])  # noqa: S603 - the launcher's own fixed command
    finally:
        if core is not None:
            core.terminate()
            with suppress(subprocess.TimeoutExpired):
                core.wait(timeout=10)


if __name__ == "__main__":  # pragma: no cover - run by the launcher on the owner's Mac
    import argparse

    parser = argparse.ArgumentParser(description="Start the Core (hidden setup) and the website together.")
    parser.add_argument("--core-data", required=True, type=Path)
    parser.add_argument("website", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    raise SystemExit(run(sys.executable, options.core_data, options.website[1:] if options.website[:1] == ["--"] else options.website))
