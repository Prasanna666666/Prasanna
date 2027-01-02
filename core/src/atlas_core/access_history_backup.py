"""Private, authenticated custody of earlier access journals. Never grants access."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ARCHIVE = "previous-access.enc"
ARCHIVE_KEY = "designation_history_chain"
HISTORY_KEY = "designation_history"
MAGIC = b"atlas-access-history-v1\x00"
NONCE = 12
MAX_HISTORY_BYTES = 16 << 20
MAX_ARCHIVE_BYTES = 24 << 20
MAX_ITEMS = 64
MAX_KEY_CHARS = 256
_KEY = re.compile(r"[a-f0-9]{64}\Z")


class AccessHistoryError(Exception):
    """Previous access history could not be preserved in this backup."""


@dataclass(frozen=True)
class ArchiveEntry:
    """One named payload stored inside a history archive: its key and raw content bytes."""

    content: bytes
    key: str


def _revision(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_private(folder: Path, name: str, limit: int, *, enforce_private: bool = True) -> bytes | None:
    """Read a file from a folder up to a size limit, optionally refusing folders that are not private."""
    try:
        try:
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        try:
            parent = os.fstat(fd)
            if enforce_private and (parent.st_uid != os.getuid() or parent.st_mode & 0o077):
                raise AccessHistoryError()
            try:
                entry = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:
                return None
            with os.fdopen(entry, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or not 1 <= info.st_size <= limit
                    or (enforce_private and (info.st_uid != os.getuid() or info.st_mode & 0o077))
                ):
                    raise AccessHistoryError()
                value = stream.read(limit + 1)
                now = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if (
                    len(value) != info.st_size
                    or _revision(os.fstat(stream.fileno())) != _revision(info)
                    or _revision(info) != _revision(now)
                    or _revision(folder.lstat())[:2] != _revision(parent)[:2]
                ):
                    raise AccessHistoryError()
                return value
        finally:
            os.close(fd)
    except OSError:
        raise AccessHistoryError() from None


def _key(value: str) -> bytes:
    if not _KEY.fullmatch(value):
        raise AccessHistoryError()
    return bytes.fromhex(value)


def open_archive(blob: bytes, key: str) -> tuple[ArchiveEntry, ...]:
    """Decrypt and parse an archive blob with a key into its entries, rejecting malformed or oversized input."""
    if not blob.startswith(MAGIC) or not len(MAGIC) + NONCE < len(blob) <= MAX_ARCHIVE_BYTES:
        raise AccessHistoryError()
    try:
        boundary = len(MAGIC) + NONCE
        clear = AESGCM(_key(key)).decrypt(blob[len(MAGIC) : boundary], blob[boundary:], MAGIC)
        payload = json.loads(clear)
        if not isinstance(payload, list) or not 1 <= len(payload) <= MAX_ITEMS:
            raise AccessHistoryError()
        result: list[ArchiveEntry] = []
        total = 0
        for row in payload:
            if not isinstance(row, dict) or set(row) != {"db", "key", "sha256"} or not all(isinstance(value, str) for value in row.values()):
                raise AccessHistoryError()
            content = base64.b64decode(row["db"], validate=True)
            total += len(content)
            if not content or total > MAX_HISTORY_BYTES or hashlib.sha256(content).hexdigest() != row["sha256"] or not 1 <= len(row["key"]) <= MAX_KEY_CHARS:
                raise AccessHistoryError()
            result.append(ArchiveEntry(content, row["key"]))
        return tuple(result)
    except (InvalidTag, ValueError, RecursionError):
        raise AccessHistoryError() from None


def pack_archive(entries: Iterable[ArchiveEntry]) -> tuple[bytes, str]:
    """Combine entries into one archive blob and return it with a digest string for the blob."""
    rows: dict[str, ArchiveEntry] = {}
    total = 0
    for entry in entries:
        digest = hashlib.sha256(entry.content).hexdigest()
        if digest in rows:
            if rows[digest] != entry:
                raise AccessHistoryError()
            continue
        total += len(entry.content)
        if not entry.content or total > MAX_HISTORY_BYTES or len(rows) >= MAX_ITEMS or not 1 <= len(entry.key) <= MAX_KEY_CHARS:
            raise AccessHistoryError()
        rows[digest] = entry
    if not rows:
        raise AccessHistoryError()
    payload = [{"sha256": digest, "db": base64.b64encode(entry.content).decode("ascii"), "key": entry.key} for digest, entry in rows.items()]
    key = secrets.token_hex(32)
    nonce = secrets.token_bytes(NONCE)
    blob = MAGIC + nonce + AESGCM(_key(key)).encrypt(nonce, json.dumps(payload, separators=(",", ":")).encode(), MAGIC)
    if len(blob) > MAX_ARCHIVE_BYTES:
        raise AccessHistoryError()
    return blob, key
