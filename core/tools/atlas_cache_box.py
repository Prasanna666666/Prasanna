"""SEC-06: the website's saved photo data and owner labels are encrypted at rest (AES-256-GCM).

The key is one 256-bit key the Core's Keychain store keeps for this website (`KeychainItems.secret("website-cache")`). It never sits in the documents
folder. Each file is sealed with its own name as associated data, so one file's blob cannot be moved into another's place. Without a key the website
reads nothing from the cache and refuses to save owner labels (nothing is ever written in clear). An older plain-JSON file is read once and written
sealed on the next save.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from atlas_core.macos import KeychainItems

KEY_NAME = "website-cache"
VERSION = 1
NONCE_BYTES = 12
_box: AESGCM | None = None


class CacheLocked(Exception):
    """No key is active; nothing may be written to the cache."""


def activate(key: bytes) -> None:
    """Set the 256-bit key that unlocks the encrypted cache for this process."""
    global _box  # noqa: PLW0603 - one key per website process, set once at start-up
    if len(key) != 32:  # noqa: PLR2004
        raise ValueError("the cache key must be 256 bits")
    _box = AESGCM(key)


def deactivate() -> None:
    """Drop the cache key so the cache is locked again."""
    global _box  # noqa: PLW0603
    _box = None


def locked() -> bool:
    """Return True when no cache key is set and the cache cannot be read."""
    return _box is None


def active() -> object:
    """The key now in use, only to tell whether data opened earlier was opened with it."""
    return _box


def key_from_keychain(items: KeychainItems | None = None) -> bytes:
    """The website's 256-bit cache key from the Keychain, created on first use (the Core's store rules: never overwritten)."""
    return bytes.fromhex((items or KeychainItems()).secret(KEY_NAME))


def seal(name: str, data: bytes) -> bytes:
    """Encrypt data for the cache under a random nonce, bound to its name, and return the sealed bytes."""
    if _box is None:
        raise CacheLocked()
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = _box.encrypt(nonce, data, name.encode())
    envelope = {"v": VERSION, "nonce": base64.b64encode(nonce).decode(), "ct": base64.b64encode(ciphertext).decode()}
    return json.dumps(envelope).encode()


def _open(name: str, blob: bytes) -> bytes | None:
    if _box is None:
        raise CacheLocked()
    try:
        envelope = json.loads(blob)
        if not isinstance(envelope, dict) or envelope.get("v") != VERSION:
            return None
        return _box.decrypt(base64.b64decode(envelope["nonce"]), base64.b64decode(envelope["ct"]), name.encode())
    except (ValueError, KeyError, TypeError, binascii.Error, InvalidTag):
        return None  # damaged, moved or from another key: treated as empty, and rebuilt


def _is_envelope(parsed: Any) -> bool:
    return isinstance(parsed, dict) and set(parsed) == {"v", "nonce", "ct"}


def load_json(path: Path, name: str) -> Any | None:
    """The saved value, or None when the file is missing, locked, damaged or moved. A plain-JSON file from before SEC-06 is read once (migration).
    A file is sealed only when its parsed keys are exactly the envelope's (audit finding 26: a byte search could mistake plain labels for a sealed file)."""
    try:
        blob = path.read_bytes()
    except OSError:
        return None
    if _box is None:
        return None
    try:
        parsed = json.loads(blob)
    except ValueError:
        return None
    if _is_envelope(parsed):
        opened = _open(name, blob)
        return None if opened is None else json.loads(opened)
    return parsed  # legacy plain JSON: read once; the next save writes it sealed


def save_json(path: Path, name: str, value: Any) -> None:
    """Write the value sealed, atomically, at mode 0600. Raises CacheLocked when no key is active.

    Each save writes its own temporary file (mkstemp, created exclusively in the same folder, mode 0600), so two writers of one path never share a
    temp name, and the rename publishes only the file that writer wrote."""
    blob = seal(name, json.dumps(value).encode())
    path.parent.mkdir(exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(blob)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
