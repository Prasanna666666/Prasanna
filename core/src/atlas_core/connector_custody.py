"""Owner-selected encrypted custody of one link. This module cannot connect or grant authority."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .backup import MIN_PASSPHRASE, SCRYPT_SALT_BYTES, _derive
from .errors import CoreError
from .migration import MigrationError, _publish_recovery, _recovery_destination

_MAGIC = b"ATLAS-CONNECTOR-KEY\x01"
_SUFFIX = ".atlasconnection"
_MAX_BYTES = 8 * 1024
_MAX_TOKEN_BYTES = 4096
_MAX_ADDRESS = 300
_MAX_PORT = 65535
_MAX_PASSPHRASE_BYTES = 512
_NONCE_BYTES = 12
_TAG_BYTES = 16
_HEADER_BYTES = len(_MAGIC) + SCRYPT_SALT_BYTES + _NONCE_BYTES
_MAX_SCOPES = 20
_CONNECTOR = re.compile(r"[a-z][a-z0-9_]{0,40}")
_HOST = re.compile(r"[a-z0-9.:-]{1,255}")


@dataclass(frozen=True)
class ArchivedConnection:
    """The secret is never included in the return value of an inspection."""

    connector: str
    address: str = field(repr=False)
    token: str = field(repr=False)
    reads: tuple[str, ...] | None = None  # CON-01: the scopes the owner allowed; None in a file made before they could be chosen
    writes: tuple[str, ...] | None = None


def _phrase(phrase: str) -> None:
    if not MIN_PASSPHRASE <= len(phrase.encode("utf-8")) <= _MAX_PASSPHRASE_BYTES or any(c in phrase for c in "\0\r\n"):
        raise CoreError("invalid_request")


def _scopes(value: Any, name: str) -> tuple[str, ...] | None:
    found = value.get(name)
    if found is None:
        return None
    if not isinstance(found, list) or len(found) > _MAX_SCOPES or not all(isinstance(s, str) and _CONNECTOR.fullmatch(s) for s in found):
        raise CoreError("invalid_request")
    return tuple(found)


def _checked_fields(value: object, allowed: frozenset[str]) -> tuple[str, str, str]:
    """The connector, address and token of an archived connection, each in its allowed form; anything else is refused."""
    if not isinstance(value, dict) or set(value) - {"reads", "writes"} != {"connector", "address", "token"}:
        raise CoreError("invalid_request")
    connector, address, token = (value[k] for k in ("connector", "address", "token"))
    if not isinstance(connector, str) or not _CONNECTOR.fullmatch(connector) or connector not in allowed:
        raise CoreError("invalid_request")
    if (
        not isinstance(address, str)
        or not 1 <= len(address) <= _MAX_ADDRESS
        or not address.isascii()
        or not address.isprintable()
        or any(ch.isspace() for ch in address)
    ):
        raise CoreError("invalid_request")
    if not isinstance(token, str) or not 1 <= len(token.encode("utf-8")) <= _MAX_TOKEN_BYTES or not token.isprintable():
        raise CoreError("invalid_request")
    return connector, address, token


def _checked_address(address: str) -> None:
    """The address must be an https URL to a plain host, with no credentials, query or fragment, and a port in range."""
    try:
        split = urlsplit(address)
        if (
            not address.startswith("https://")
            or not split.hostname
            or not _HOST.fullmatch(split.hostname)
            or split.username is not None
            or split.password is not None
            or split.query
            or split.fragment
        ):
            raise ValueError
        if split.port is not None and not 1 <= split.port <= _MAX_PORT:
            raise ValueError
    except ValueError:
        raise CoreError("invalid_request") from None


def _checked(value: object, allowed: frozenset[str]) -> ArchivedConnection:
    connector, address, token = _checked_fields(value, allowed)
    _checked_address(address)
    return ArchivedConnection(connector, address, token, _scopes(value, "reads"), _scopes(value, "writes"))


def _payload(connection: ArchivedConnection) -> dict[str, object]:
    payload: dict[str, object] = {"connector": connection.connector, "address": connection.address, "token": connection.token}
    kept = {"reads": connection.reads, "writes": connection.writes}
    return payload | {name: list(scopes) for name, scopes in kept.items() if scopes is not None}


def _wrap(connection: ArchivedConnection, phrase: str) -> bytes:
    salt, nonce = secrets.token_bytes(SCRYPT_SALT_BYTES), secrets.token_bytes(_NONCE_BYTES)
    key, _ = _derive(phrase, salt)
    header = _MAGIC + salt + nonce
    return header + AESGCM(key).encrypt(nonce, json.dumps(_payload(connection), separators=(",", ":"), ensure_ascii=False).encode(), header)


def _read(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not _HEADER_BYTES + _TAG_BYTES < before.st_size <= _MAX_BYTES:
                raise ValueError
            wire = stream.read(_MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if len(wire) != before.st_size or (before.st_mtime_ns, before.st_ctime_ns, before.st_size) != (after.st_mtime_ns, after.st_ctime_ns, after.st_size):
                raise ValueError
            visible = path.lstat()
            if (visible.st_dev, visible.st_ino) != (before.st_dev, before.st_ino) or not wire.startswith(_MAGIC):
                raise ValueError
            return wire
    except (OSError, ValueError):
        raise CoreError("invalid_request") from None


def reveal(path: Path, phrase: str, review: str, *, allowed: frozenset[str]) -> ArchivedConnection:
    """Return one exact authenticated credential to a caller's in-memory confirmation flow only."""
    if not re.fullmatch(r"[a-f0-9]{64}", review):
        raise CoreError("invalid_request")
    connection, checked = _open(path, phrase, allowed)
    if not secrets.compare_digest(review, checked):
        raise CoreError("conflict")
    return connection


def _open(path: Path, phrase: str, allowed: frozenset[str]) -> tuple[ArchivedConnection, str]:
    _phrase(phrase)
    wire = _read(path)
    salt = wire[len(_MAGIC) : len(_MAGIC) + SCRYPT_SALT_BYTES]
    nonce = wire[len(_MAGIC) + SCRYPT_SALT_BYTES : _HEADER_BYTES]
    wrapping_key, _ = _derive(phrase, salt)
    try:
        plain = AESGCM(wrapping_key).decrypt(nonce, wire[_HEADER_BYTES:], wire[:_HEADER_BYTES])
        value = _checked(json.loads(plain), allowed)
    except (InvalidTag, ValueError, CoreError, RecursionError):
        raise CoreError("invalid_request") from None
    return value, hashlib.sha256(wire).hexdigest()


def inspect(path: Path, phrase: str, *, allowed: frozenset[str]) -> dict[str, object]:
    """Open a connector connection with its phrase and return its connector, host and review status."""
    connection, review = _open(path, phrase, allowed)
    return {"connector": connection.connector, "host": urlsplit(connection.address).hostname, "review_sha256": review, "connected": False}


def review_is_current(path: Path, review: str) -> bool:
    """Check the same ciphertext again before a later step can change anything."""
    if not re.fullmatch(r"[a-f0-9]{64}", review):
        return False
    try:
        return secrets.compare_digest(hashlib.sha256(_read(path)).hexdigest(), review)
    except CoreError:
        return False


def save(
    destination: Path,
    phrase: str,
    connection: ArchivedConnection,
    *,
    allowed: frozenset[str],
    current: Callable[[], bool],
) -> dict[str, object]:
    """Encrypt an already selected link; the last check must still recognize that exact link."""
    _phrase(phrase)
    if destination.suffix.lower() != _SUFFIX or not current():
        raise CoreError("forbidden")
    checked = _checked(_payload(connection), allowed)
    try:
        with _recovery_destination(destination) as (target, parent), tempfile.TemporaryDirectory(prefix=".atlas-connection-", dir=target.parent) as work:
            staged = Path(work) / "checked"
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(_wrap(checked, phrase))
                stream.flush()
                os.fsync(stream.fileno())
            result, review = _open(staged, phrase, allowed)
            if result != checked or not current():
                raise CoreError("forbidden")
            _publish_recovery(staged, target, parent)
            os.fsync(parent)
    except (OSError, MigrationError):
        raise CoreError("conflict") from None
    return {"connector": checked.connector, "review_sha256": review, "connected": False}
