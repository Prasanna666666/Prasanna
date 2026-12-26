"""UC-027: a paired device's last successful check is kept across a restart, and a revoked device keeps none."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.errors import CoreError
from atlas_core.identity import ClientRegistry, sign_request

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _enrol(path, client_id: str = "device-1") -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    ClientRegistry(path=path).register(client_id, key.public_key())
    return key


def _accept(path, key: Ed25519PrivateKey, client_id: str, at: datetime) -> None:
    registry = ClientRegistry(path=path)
    headers = sign_request(key, client_id, "GET", "/v1/devices", b"", at)
    assert registry.verify("GET", "/v1/devices", headers, b"", at) == client_id


def test_the_last_accepted_request_survives_a_restart(tmp_path):
    path = tmp_path / "clients.json"
    key = _enrol(path)
    at = NOW + timedelta(minutes=5)
    _accept(path, key, "device-1", at)

    restarted = ClientRegistry(path=path)
    assert restarted.last_ok("device-1") == at


def test_a_later_accepted_request_replaces_the_stored_time(tmp_path):
    path = tmp_path / "clients.json"
    key = _enrol(path)
    _accept(path, key, "device-1", NOW + timedelta(minutes=5))
    later = NOW + timedelta(minutes=20)
    _accept(path, key, "device-1", later)

    assert ClientRegistry(path=path).last_ok("device-1") == later


def test_a_device_never_checked_has_no_time_after_a_restart(tmp_path):
    path = tmp_path / "clients.json"
    _enrol(path)

    assert ClientRegistry(path=path).last_ok("device-1") is None


def test_a_rejected_request_does_not_move_the_stored_time(tmp_path):
    path = tmp_path / "clients.json"
    key = _enrol(path)
    first = NOW + timedelta(minutes=5)
    _accept(path, key, "device-1", first)

    bad = sign_request(Ed25519PrivateKey.generate(), "device-1", "GET", "/v1/devices", b"", NOW + timedelta(minutes=9))
    with pytest.raises(CoreError):
        ClientRegistry(path=path).verify("GET", "/v1/devices", bad, b"", NOW + timedelta(minutes=9))

    assert ClientRegistry(path=path).last_ok("device-1") == first


def test_a_revoked_device_keeps_no_last_check_now_or_after_a_restart(tmp_path):
    """UC-027: revocation clears the active last-check time; a revoked device shows none, and the cleared state survives a restart."""
    path = tmp_path / "clients.json"
    key = _enrol(path)
    _accept(path, key, "device-1", NOW + timedelta(minutes=5))
    registry = ClientRegistry(path=path)
    assert registry.last_ok("device-1") is not None

    registry.revoke("device-1")

    assert registry.last_ok("device-1") is None
    assert ClientRegistry(path=path).last_ok("device-1") is None


def test_a_verified_request_still_completes_under_the_bound_with_the_stored_time(tmp_path):
    """UC-027: writing the last-check time on every accepted request does not slow an ordinary signed request noticeably."""
    path = tmp_path / "clients.json"
    key = _enrol(path)
    registry = ClientRegistry(path=path)
    started = time.perf_counter()
    for index in range(20):
        at = NOW + timedelta(seconds=index)
        headers = sign_request(key, "device-1", "GET", "/v1/devices", b"", at)
        assert registry.verify("GET", "/v1/devices", headers, b"", at) == "device-1"
    per_request = (time.perf_counter() - started) / 20

    assert per_request < 0.25, f"a verified request took {per_request:.3f}s on average"


def test_uc027_the_stored_time_is_kept_until_revocation_and_is_not_aged_out(tmp_path):
    """UC-027 retention: the last accepted request is kept for the life of the pairing, across restarts, with no age-based pruning.
    Only revocation or a fresh accepted request changes it."""
    path = tmp_path / "clients.json"
    key = _enrol(path)
    old = NOW - timedelta(days=400)
    _accept(path, key, "device-1", old)

    for _ in range(3):
        assert ClientRegistry(path=path).last_ok("device-1") == old


def test_uc027_a_device_paired_again_under_the_same_id_inherits_no_earlier_time(tmp_path):
    """UC-027 retention: a revoked pairing's time is not carried to a new pairing that reuses the device id."""
    path = tmp_path / "clients.json"
    key = _enrol(path)
    _accept(path, key, "device-1", NOW + timedelta(minutes=5))
    registry = ClientRegistry(path=path)
    registry.revoke("device-1")

    new_key = Ed25519PrivateKey.generate()
    registry.register("device-1", new_key.public_key())

    assert ClientRegistry(path=path).last_ok("device-1") is None
