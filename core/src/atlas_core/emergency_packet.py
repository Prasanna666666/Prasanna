"""Offline writer and reader for a manually delivered, read-only Atlas emergency packet. Nothing is sent and no Atlas data is opened."""

from __future__ import annotations

import argparse
import base64
import errno
import getpass
import os
import re
import stat
import sys
import tempfile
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
_UNSAVED = "Couldn't save the packet. Use plain text of at most 16 KiB and a new file name."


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
    if not _plain_text(instructions):
        raise ValueError(_FAILURE)
    return instructions


# Emoji flag sequences (England, Scotland, Wales): a black flag base, tag letters or digits, then the cancel tag.
_FLAG_TAG_SEQUENCE = re.compile("\U0001f3f4[\U000e0020-\U000e007e]+\U000e007f")
# Marks used by mixed Arabic/Hebrew/Latin text. Bidi overrides and isolates are not in this set and stay refused.
_DIRECTIONAL_MARKS = "\u200e\u200f"


def _plain_text(instructions: str) -> bool:
    # Preserve the joining controls used by ordinary Persian/Indic writing and emoji, the directional marks used
    # in mixed-script text, and complete emoji flag tag sequences. Other format controls (including bidi overrides
    # and isolates) and tag characters outside a complete flag sequence remain disallowed.
    joiners = "\u200c\u200d"
    if not instructions.translate(str.maketrans("", "", joiners)).strip():
        return False
    remaining = _FLAG_TAG_SEQUENCE.sub("", instructions)
    return not any(unicodedata.category(char) in {"Cc", "Cf"} and char not in "\n\r\t" + joiners + _DIRECTIONAL_MARKS for char in remaining)


def seal_packet(instructions: str) -> tuple[bytes, str]:
    """Encrypt the reviewed instructions under a fresh key. Returns the packet and its access code; the code is never in the packet."""
    clear = instructions.encode("utf-8")
    if len(clear) > _TEXT_LIMIT or not _plain_text(instructions):
        raise ValueError(_UNSAVED)
    key, nonce = AESGCM.generate_key(bit_length=_KEY_BYTES * 8), os.urandom(_NONCE_BYTES)
    return _HEADER + nonce + AESGCM(key).encrypt(nonce, clear, _HEADER), base64.b64encode(key).decode("ascii")


def read_packet(file: Path, code: str) -> str:
    """Read and decode an emergency packet file using its code, refusing unsafe file types."""
    descriptor = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(_FAILURE)
        return open_packet(stream.read(_PACKET_LIMIT + 1), code)


def _sync_directory(directory: Path) -> None:
    """Flush the directory entry for a new file where the platform supports directory sync."""
    if os.name == "nt" or not hasattr(os, "O_DIRECTORY"):
        return
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    except OSError as error:
        # Some filesystems and platforms do not implement directory sync; the file itself was already synced.
        if error.errno not in {errno.EINVAL, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}:
            raise
    finally:
        os.close(descriptor)


def _save_new_packet(file: Path, packet: bytes) -> None:
    """Publish a complete encrypted snapshot atomically, never replacing an existing file."""
    pending: Path | None = None
    try:
        # A private sibling guarantees the eventual link is on the same filesystem.
        with tempfile.NamedTemporaryFile(mode="wb", prefix=".atlas-emergency-", dir=file.parent, delete=False) as stream:
            pending = Path(stream.name)
            if stream.write(packet) != len(packet):
                raise OSError("incomplete packet write")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(pending, file, follow_symlinks=False)  # publication fails if the destination already exists
        try:
            _sync_directory(file.parent)
        except OSError:
            # The new directory entry is not known to be durable, so withdraw it rather than report a publication.
            try:
                file.unlink(missing_ok=True)
            except OSError:
                print("Could not withdraw the unconfirmed encrypted packet.", file=sys.stderr)
            raise
    finally:
        if pending is not None:
            try:
                pending.unlink(missing_ok=True)
            except OSError:
                # A filesystem that refuses cleanup may retain an encrypted temporary file;
                # it must not conceal a successful, complete publication or replace any file.
                print("Could not remove the encrypted temporary file.", file=sys.stderr)


def _write(file: Path) -> int:
    """The owner types the instructions, reviews the exact text, and only then saves it to a new file."""
    print("Type the emergency instructions. End with a line holding only a full stop.", file=sys.stderr)
    lines: list[str] = []
    try:
        while (line := input()) != ".":
            lines.append(line)
        instructions = "".join(f"{line}\n" for line in lines)
        packet, code = seal_packet(instructions)
        print(f"Review the exact instructions:\n{instructions}", end="")
        if input("Type save to write the encrypted packet: ") != "save":
            print("Nothing was saved.", file=sys.stderr)
            return 1
        _save_new_packet(file, packet)
    except (OSError, ValueError, EOFError):
        print(_UNSAVED, file=sys.stderr)
        return 1
    print(f"Saved. Access code (shown once, keep it apart from the file): {code}\nAtlas sent nothing.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Write or read an emergency packet from the command line and return an exit code."""
    parser = argparse.ArgumentParser(description="Write or read an Atlas emergency packet without connecting to Atlas.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--write", action="store_true", help="type, review and save a new packet instead of reading one")
    arguments = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stderr.isatty() or not sys.stdout.isatty():
        print("Use an interactive terminal so Atlas can hide the code and avoid redirecting the instructions.", file=sys.stderr)
        return 2
    if arguments.write:
        return _write(arguments.file)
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
