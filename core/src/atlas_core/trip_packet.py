"""Owner-reviewed encrypted trip snapshot, opened offline without any Atlas account or network."""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

HEADER = b"ATLAS-TRIP-1\n"
MAX_FILES = 4
MAX_FILENAME = 120
MAX_FILES_BYTES = 2 * 1024 * 1024
MAX_TEXT_BYTES = 24 * 1024
MAX_PACKET = MAX_FILES_BYTES * 2 + MAX_TEXT_BYTES + 1024
NONCE_SIZE = 12
KEY_SIZE = 32


def _check_filename(name: Any, seen: set[str]) -> str:
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > MAX_FILENAME
        or not name.isprintable()
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or name.casefold() in seen
    ):
        raise ValueError("bad filename")
    return name


def files(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Owner-selected file bytes only: never opens a path. Filenames are data, not destinations."""
    if not isinstance(raw, list) or len(raw) > MAX_FILES:
        raise ValueError("bad files")
    seen: set[Any] = set()
    size = 0
    out = []
    for row in raw:
        if not isinstance(row, dict) or set(row) != {"name", "base64"}:
            raise ValueError("bad file")
        name = _check_filename(row["name"], seen)
        seen.add(name.casefold())
        data = base64.b64decode(row["base64"], validate=True)
        size += len(data)
        if not data or size > MAX_FILES_BYTES:
            raise ValueError("file limit")
        out.append({"name": name, "base64": base64.b64encode(data).decode("ascii"), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return out


def seal(snapshot: dict[str, Any], selected: list[dict[str, Any]]) -> tuple[bytes, str]:
    """Seal a trip snapshot and the selected items into an encrypted packet; return the packet and its access code."""
    if len(json.dumps(snapshot, ensure_ascii=False).encode()) > MAX_TEXT_BYTES:
        raise ValueError("snapshot too large")
    clear = json.dumps({"snapshot": snapshot, "files": files(selected)}, ensure_ascii=False, separators=(",", ":")).encode()
    key, nonce = AESGCM.generate_key(bit_length=256), os.urandom(NONCE_SIZE)
    packet = HEADER + nonce + AESGCM(key).encrypt(nonce, clear, HEADER)
    if len(packet) > MAX_PACKET:
        raise ValueError("packet too large")
    return packet, base64.b64encode(key).decode("ascii")


def open_packet(packet: bytes, code: str) -> dict[str, Any]:
    """Open an encrypted trip packet with its code and return the snapshot inside."""
    try:
        if not packet.startswith(HEADER) or len(packet) > MAX_PACKET:
            raise ValueError("bad packet")
        key = base64.b64decode(code, validate=True)
        if len(key) != KEY_SIZE or base64.b64encode(key).decode() != code:
            raise ValueError("bad code")
        encrypted = packet[len(HEADER) :]
        payload = json.loads(AESGCM(key).decrypt(encrypted[:NONCE_SIZE], encrypted[NONCE_SIZE:], HEADER))
        if not isinstance(payload, dict) or set(payload) != {"snapshot", "files"} or not isinstance(payload["snapshot"], dict):
            raise ValueError("bad payload")
        checked = files([{"name": row["name"], "base64": row["base64"]} for row in payload["files"]])
        if checked != payload["files"]:
            raise ValueError("bad manifest")
        return payload
    except (InvalidTag, ValueError, TypeError, KeyError, UnicodeError) as exc:
        raise ValueError("Cannot open trip packet. Check file and access code.") from exc


def read_packet(path: Path, code: str) -> dict[str, Any]:
    """Read a trip packet file without following links, and open it with its code."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("Choose a packet file")
        return open_packet(handle.read(MAX_PACKET + 1), code)


def extract_selected(payload: dict[str, Any], directory: Path) -> None:
    """Explicit offline extraction only; never overwrite existing files or infer paths from the manifest."""
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("Choose an existing private directory")
    rows = payload["files"]
    if any((directory / row["name"]).exists() for row in rows):
        raise ValueError("A selected filename already exists; choose an empty directory")
    for row in rows:
        fd = os.open(directory / row["name"], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(base64.b64decode(row["base64"], validate=True))


def main() -> int:
    """Command-line entry point that opens an encrypted trip packet offline and prints its contents."""
    parser = argparse.ArgumentParser(description="Open an encrypted Atlas trip packet offline. Nothing is sent.")
    parser.add_argument("packet", type=Path)
    parser.add_argument("--extract-dir", type=Path, help="Explicitly extract the selected files to your private directory")
    args = parser.parse_args()
    if not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        print("Use an interactive terminal to protect the access code and private itinerary.", file=sys.stderr)
        return 2
    try:
        payload = read_packet(args.packet, getpass.getpass("Trip packet access code: "))
        print(json.dumps(payload["snapshot"], indent=2, ensure_ascii=False))
        print("Selected files:", ", ".join(row["name"] for row in payload["files"]) or "none")
        print("Offline snapshot only; current reservations, maps, rules and dates may have changed.")
        if args.extract_dir:
            extract_selected(payload, args.extract_dir)
    except (OSError, ValueError):
        print("Could not open or extract the trip packet.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
