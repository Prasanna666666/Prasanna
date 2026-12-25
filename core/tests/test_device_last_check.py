"""UC-027: a paired device's last successful check is kept across a restart, and a revoked device keeps none."""

from __future__ import annotations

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
