"""Device pairing and revocation for remote clients (Stage 8; the iPhone client is a later, separate build, this is the Core side it will use).

* **Pairing is an owner act.** Only an enrolled OWNER client can open a pairing offer. The offer is a single-use code that lives five minutes; only its hash is kept; five wrong guesses close it. A device that
  presents the code and its public key is registered as an ordinary (member) client, never an owner.
* **The device can check the Core.** The offer carries the fingerprint of the Core's identity key. The Core signs the pairing transcript (the device's key, a nonce) with that key, so a device that pinned the
  fingerprint rejects an impostor in the middle. The identity key is created once, in the Core's own folder (mode 0600).
* **Revocation is immediate, durable and total.** A revoked device's signed requests are refused (`forbidden`) from the next request on, and the revocation survives a restart. The last owner client cannot be
  revoked (that would lock the owner out of their own Atlas), and a member can revoke nothing.
* **No public ports.** This module opens no listener and nothing in the Core binds an Internet address: the Core serves the owner-only Unix socket, and any remote channel is a separate, owner-controlled
  relay or VPN seam in front of it that must present a device signature like any other client.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from .identity import ClientRegistry, write_durably

OFFER_TTL = timedelta(minutes=5)
OFFLINE_AFTER = timedelta(minutes=10)  # UC-033: a paired device not heard from for this long is shown as offline, never as connected
MAX_WRONG_CODES = 5


class DeviceError(Exception):
    """A pairing or revocation step was refused. Carries a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Offer:
    """A pairing offer shown to the owner: its one-time code, the core fingerprint and when it expires."""

    code: str  # shown once to the owner (a QR code on screen); never stored in the clear
    core_fingerprint: str
    expires_at: datetime


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


class CoreIdentity:
    """The Core's own Ed25519 identity key, created once and kept in its folder."""

    def __init__(self, path: Path) -> None:
        if path.exists():
            self._key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text()))
        else:
            self._key = Ed25519PrivateKey.from_private_bytes(secrets.token_bytes(32))
            # Audit finding (devices.py nit): written durably, so a crash cannot leave an empty key file that stops every later start.
            write_durably(path, base64.b64encode(self._key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode())

    @property
    def fingerprint(self) -> str:
        """Return the hex fingerprint of the core public key."""
        return hashlib.sha256(self._key.public_key().public_bytes_raw()).hexdigest()

    @property
    def public_key(self) -> Ed25519PublicKey:
        """Return the core public key."""
        return self._key.public_key()

    def prove(self, device_key: Ed25519PublicKey, nonce: str) -> bytes:
        """Sign a device key and nonce with the core key to prove the core identity."""
        return self._key.sign(device_key.public_bytes_raw() + nonce.encode())

    def sign_reply(self, message: bytes) -> bytes:
        """Only the fixed, domain-separated Core reply encoder calls this."""
        if not message.startswith(b"atlas-core-reply/v1\n"):
            raise ValueError("invalid_reply_domain")
        return self._key.sign(message)


def verify_core(pinned_fingerprint: str, core_public_key: Ed25519PublicKey, proof: bytes, device_key: Ed25519PublicKey, nonce: str) -> bool:
    """Run by the DEVICE: the key the Core presented must hash to the fingerprint pinned from the offer, and must have signed this device's key and nonce."""
    if not hmac.compare_digest(hashlib.sha256(core_public_key.public_bytes_raw()).hexdigest(), pinned_fingerprint):
        return False
    try:
        core_public_key.verify(proof, device_key.public_bytes_raw() + nonce.encode())
    except InvalidSignature:
        return False
    return True


class DeviceDirectory:
    """Directory of paired devices, kept in the client registry and saved to a file."""

    def __init__(self, registry: ClientRegistry, identity: CoreIdentity, path: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._registry, self._identity, self._path, self._clock = registry, identity, path, clock
        self._lock = threading.Lock()
        self._offer: tuple[str, datetime, int, str] | None = None  # hash, expiry, guesses, issuing owner
        self._devices: dict[str, dict[str, str | None]] = json.loads(path.read_text()) if path.exists() else {}

    def _save(self) -> None:
        write_durably(self._path, json.dumps(self._devices))

    def open_offer(self, by_client: str) -> Offer:
        """Open a pairing offer for a client and return it with a one-time code."""
        with self._lock:
            if not self._registry.is_owner(by_client):
                raise DeviceError("owner_only")
            code = secrets.token_urlsafe(12)
            expires = self._clock() + OFFER_TTL
            self._offer = (_hash(code), expires, 0, by_client)  # a new offer replaces any open one
        return Offer(code, self._identity.fingerprint, expires)

    def pair(self, code: str, device_id: str, label: str, device_key: Ed25519PublicKey, nonce: str) -> bytes:
        """Register a device and return the Core's proof for it to verify. Every refusal is the same code, so a guess learns nothing."""
        with self._lock:
            offer = self._offer
            if offer is None or offer[1] <= self._clock() or offer[2] >= MAX_WRONG_CODES or not self._registry.is_owner(offer[3]):
                raise DeviceError("no_open_offer")
            if not hmac.compare_digest(_hash(code), offer[0]):
                self._offer = (offer[0], offer[1], offer[2] + 1, offer[3])
                raise DeviceError("no_open_offer")
            self._offer = None  # single-use
            if self._registry.known(device_id):
                raise DeviceError("no_open_offer")
            previous = self._devices.get(device_id)
            self._devices[device_id] = {"label": label[:60], "paired_at": self._clock().isoformat(), "revoked_at": None}
            try:
                # Make the display row durable first. A power loss here can leave an inactive row,
                # but cannot leave an authorised client that the owner cannot find or revoke.
                self._save()
                if not self._registry.enrol(device_id, device_key):
                    raise DeviceError("no_open_offer")
            except BaseException:
                if previous is None:
                    self._devices.pop(device_id, None)
                else:
                    self._devices[device_id] = previous
                raise
        return self._identity.prove(device_key, nonce)

    def devices(self) -> list[dict[str, str | bool | None]]:
        # The durable signing registry is authoritative even when the optional display timestamp wasn't saved.
        """Return the paired devices with their state and expiry."""
        now = self._clock()
        with self._lock:
            return [
                {
                    "device_id": i,
                    **d,
                    "revoked": not self._registry.is_active(i),
                    "last_ok_at": seen.isoformat() if (seen := self._registry.last_ok(i)) is not None else None,
                    "state": self._state(i, now),
                }
                for i, d in sorted(self._devices.items())
                if self._registry.known(i)
            ]

    def _state(self, device_id: str, now: datetime) -> str:
        """UC-033: the explicit connection state a client shows for a paired device. Caller holds the lock."""
        if not self._registry.is_active(device_id):
            return "revoked"
        seen = self._registry.last_ok(device_id)
        if seen is None:
            return "not_seen"
        return "online" if now - seen <= OFFLINE_AFTER else "offline"

    def is_paired_owner_device(self, device_id: str) -> bool:
        """PAIR-OWNER: a device this Core paired (an owner act), still enrolled and not revoked. Such a device is never an owner; routes that opt in treat it as the owner."""
        with self._lock:
            entry = self._devices.get(device_id)
            return entry is not None and entry.get("revoked_at") is None and self._registry.is_active(device_id) and not self._registry.is_owner(device_id)

    def revoke(self, by_client: str, device_id: str) -> None:
        """Revoke a paired device on behalf of a client."""
        with self._lock:
            if not self._registry.is_owner(by_client):
                raise DeviceError("owner_only")
            if not self._registry.known(device_id):
                raise DeviceError("unknown_device")
            if self._registry.is_owner(device_id) and self._registry.owner_count() <= 1:
                raise DeviceError("last_owner")  # revoking it would lock the owner out of their own Atlas
            was_active = self._registry.is_active(device_id)
            self._registry.revoke(device_id)
            if device_id in self._devices and was_active and self._devices[device_id]["revoked_at"] is None:
                self._devices[device_id]["revoked_at"] = self._clock().isoformat()
                self._save()
