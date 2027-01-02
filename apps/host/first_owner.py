"""Once, on a new Atlas data folder: enrol the native Mac app's public key as the OWNER client, before the boot service is installed.

The Core is started here with its usual one-time code on standard input, the app's key is enrolled with that code over the owner-only socket, and the Core is stopped.
This adds no route and no authority: it is the first-run enrolment the Core already has, and it is refused if an owner is already enrolled.

    python3 apps/host/first_owner.py --data-dir DIR --client-id ID --public-key BASE64 [-- extra atlas_core.serve options]
"""

from __future__ import annotations

import argparse
import http.client
import json
import socket
import sys
from pathlib import Path

from atlas_core.launcher import CoreProcess, LaunchFailed

SOCKET_NAME = "core.sock"


class _Unix(http.client.HTTPConnection):
    def __init__(self, path: Path) -> None:
        super().__init__("localhost", timeout=10)
        self._path = str(path)

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def enrol(socket_path: Path, client_id: str, public_key: str, code: str) -> int:
    """The HTTP status of the Core's answer (201 when enrolled)."""
    body = json.dumps(
        {
            "client_id": client_id,
            "public_key": public_key,
            "role": "owner",
            "bootstrap_code": code,
        }
    ).encode()
    connection = _Unix(socket_path)
    try:
        connection.request(
            "POST",
            "/v1/enrol",
            body,
            {"x-atlas-api-version": "1.1", "content-type": "application/json"},
        )
        return connection.getresponse().status
    finally:
        connection.close()


def run(
    data_dir: Path,
    client_id: str,
    public_key: str,
    extra: tuple[str, ...] = (),
    *,
    config_factory: str = "host",
) -> bool:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    socket_path = data_dir / SOCKET_NAME
    core = CoreProcess(
        data_dir,
        socket_path,
        config_factory=config_factory,
        allow_custom_factory=config_factory != "host",
        extra_args=extra,
    )
    core.start()
    try:
        return (
            enrol(socket_path, client_id, public_key, core.bootstrap_code or "")
            == http.client.CREATED
        )
    finally:
        core.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--public-key", required=True)
    parser.add_argument("serve_options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    extra = tuple(
        args.serve_options[1:]
        if args.serve_options[:1] == ["--"]
        else args.serve_options
    )
    try:
        done = run(args.data_dir.resolve(), args.client_id, args.public_key, extra)
    except (LaunchFailed, OSError):
        print("The Core did not start; nothing was enrolled.", file=sys.stderr)
        return 1
    if not done:
        print(
            "Not enrolled: an owner is already enrolled for this data folder, or the values are not valid.",
            file=sys.stderr,
        )
        return 1
    print("Owner enrolled. Install the service, then press Connect in the Mac app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
