"""What the boot service runs: wait (bounded) until the private relay address exists, then become the Core (`python -m atlas_core.serve`).

After a restart the VPN or network interface can come up later than the login session; the Core tries the relay only once, so this waits for the address first.
The address rule is the relay's own (`permitted_bind`): a public or wildcard address is refused here as it is there. If the address never appears, the Core still starts,
so the Mac itself keeps working; it then reports that the private relay is unavailable.

    python3 apps/host/run_core.py --data-dir DIR [--relay-bind HOST:PORT] [--wait-seconds N] [-- extra atlas_core.serve options]
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path

from atlas_core.relay import permitted_bind

SOCKET_NAME = "core.sock"
WAIT_SECONDS = 300.0


def address_present(host: str) -> bool:
    """True if this machine holds the address now (a bind to any free port succeeds; nothing listens)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, 0))
        except OSError:
            return False
    return True


def wait_for(
    host: str,
    seconds: float,
    present: Callable[[str], bool] = address_present,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    deadline = time.monotonic() + seconds
    while not present(host):
        if time.monotonic() >= deadline:
            return False
        sleep(2.0)
    return True


DOCUMENTS_FILE, PHOTOS_FILE = (
    ".atlas_docs_folder",
    ".atlas_photos_folder",
)  # in the home folder: what the owner chose in Settings or in the set-up
PHONE_FILE = "phone-address"  # in the data folder: HOST:PORT for the paired iPhone (scripts/connect_iphone.command)


def _line(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def chosen_folders(home: Path, options: list[str]) -> list[str]:
    """The folders the owner already chose, for a Core started without naming any (the Mac app, and the start at sign-in)."""
    if any(
        item.startswith(("--documents-source", "--photos-source")) for item in options
    ):
        return []
    documents, photos = _line(home / DOCUMENTS_FILE), _line(home / PHOTOS_FILE)
    if not documents:
        return []
    return [
        "--documents-source",
        f"documents={documents}",
        "--photos-source",
        f"photos={photos or documents}",
    ]


def phone_address(data_dir: Path) -> str | None:
    """The private address the owner set for the iPhone, or None. A public or malformed address is ignored."""
    saved = _line(data_dir / PHONE_FILE)
    host, _, port = saved.rpartition(":")
    return saved if port.isdigit() and permitted_bind(host) else None


def serve_command(
    python: str, data_dir: Path, relay_bind: str | None, extra: list[str]
) -> list[str]:
    command = [
        python,
        "-m",
        "atlas_core.serve",
        "--data-dir",
        str(data_dir),
        "--socket",
        str(data_dir / SOCKET_NAME),
    ]
    if relay_bind:
        command += ["--relay-bind", relay_bind]
    return command + extra


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--relay-bind")
    parser.add_argument("--wait-seconds", type=float, default=WAIT_SECONDS)
    parser.add_argument("serve_options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.serve_options[:1] == ["--"]:
        args.serve_options = args.serve_options[1:]
    if args.relay_bind and not permitted_bind(args.relay_bind.rpartition(":")[0]):
        parser.error(
            "--relay-bind must be a private or VPN IPv4 address and a port; a public or wildcard address is refused"
        )
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse(argv)
    args.relay_bind = args.relay_bind or phone_address(args.data_dir)
    args.serve_options += chosen_folders(Path.home(), args.serve_options)
    if args.relay_bind:
        wait_for(args.relay_bind.rpartition(":")[0], args.wait_seconds)
    command = serve_command(
        sys.executable, args.data_dir.resolve(), args.relay_bind, args.serve_options
    )
    os.execv(
        command[0], command
    )  # fixed program and arguments, no shell; the same process, so launchd supervises the Core itself


if __name__ == "__main__":
    main()
