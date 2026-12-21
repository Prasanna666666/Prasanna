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
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from atlas_core_link import WEBSITE_CLIENT, LinkError, load_owner_key

SEED_BYTES = 32
READY_TIMEOUT_SECONDS = 60.0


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


def start_core(command: list[str], stdout_timeout: float = READY_TIMEOUT_SECONDS) -> tuple[subprocess.Popen, str]:
    """Start the Core with its one-time code on standard input. Returns (process, code). Raises if it does not report READY."""
    code = new_code()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)  # noqa: S603 - the launcher's own fixed command, never user text
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(code + "\n")
    process.stdin.flush()
    process.stdin.close()
    deadline = time.monotonic() + stdout_timeout
    line = ""
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        if line.strip() == "READY" or line == "" or process.poll() is not None:
            break
    if line.strip() != "READY":
        process.terminate()
        raise LinkError("The Core did not start.")
    return process, code


def enrol_website(socket_path: Path, key_path: Path, code: str, client_factory: Callable[..., Any] | None = None) -> None:
    """Enrol the website as the owner. Only for a key that was just written; an existing link is never re-enrolled."""
    from atlas_client import AtlasClient  # the Core's client, shipped with the Core

    factory = client_factory or AtlasClient
    client = factory(str(socket_path), load_owner_key(key_path), WEBSITE_CLIENT)
    client.enrol_self(bootstrap_code=code)


def setup(command: list[str], socket_path: Path, key_path: Path, client_factory: Callable[..., Any] | None = None) -> subprocess.Popen | None:
    """First run: make the key, start the Core and enrol the website. Later runs: only start the Core. Returns the Core process."""
    fresh = write_owner_key(key_path)
    process, code = start_core(command)
    if fresh:
        try:
            enrol_website(socket_path, key_path, code, client_factory)
        except BaseException:
            process.terminate()
            raise
    del code
    return process
