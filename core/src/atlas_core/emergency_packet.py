"""Offline reader for a manually delivered, read-only Atlas emergency packet."""

from __future__ import annotations

import argparse
import base64
import getpass
import os
import stat
import sys
import unicodedata
import warnings
from collections.abc import Sequence
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_HEADER = b"ATLAS-EMERGENCY-1\n"
_TEXT_LIMIT = 16_384
_KEY_BYTES = 32
_CODE_LENGTH = 44
_NONCE_BYTES = 12
_TAG_BYTES = 16
_OVERHEAD = len(_HEADER) + _NONCE_BYTES + _TAG_BYTES
_PACKET_LIMIT = _OVERHEAD + _TEXT_LIMIT
_FAILURE = "Couldn't open the packet. Check the file and its access code."


def open_packet(packet: bytes, code: str) -> str:
    """Open one Atlas AES-GCM packet without consulting Atlas data or configuration."""
    if len(code) != _CODE_LENGTH or not packet.startswith(_HEADER) or not _OVERHEAD < len(packet) <= _PACKET_LIMIT:
        raise ValueError(_FAILURE)
    try:
        key = base64.b64decode(code, validate=True)
        if len(key) != _KEY_BYTES or base64.b64encode(key).decode("ascii") != code:
            raise ValueError(_FAILURE)
        sealed = packet[len(_HEADER) :]
        instructions = AESGCM(key).decrypt(sealed[:_NONCE_BYTES], sealed[_NONCE_BYTES:], _HEADER).decode("utf-8")
    except (InvalidTag, ValueError):
        raise ValueError(_FAILURE) from None
    if not instructions.strip() or any(unicodedata.category(char) in {"Cc", "Cf"} and char not in "\n\r\t" for char in instructions):
        raise ValueError(_FAILURE)
    return instructions


def read_packet(file: Path, code: str) -> str:
    descriptor = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(_FAILURE)
        return open_packet(stream.read(_PACKET_LIMIT + 1), code)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read an Atlas emergency packet without connecting to Atlas.")
    parser.add_argument("file", type=Path)
    arguments = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stderr.isatty() or not sys.stdout.isatty():
        print("Use an interactive terminal so Atlas can hide the code and avoid redirecting the instructions.", file=sys.stderr)
        return 2
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            code = getpass.getpass("Packet access code: ")
        instructions = read_packet(arguments.file, code)
    except (OSError, ValueError, EOFError, getpass.GetPassWarning):
        print(_FAILURE, file=sys.stderr)
        return 1
    print(instructions)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
