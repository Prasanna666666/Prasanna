"""Encrypted, inert history of previously paired devices; never a source of active trust."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from .access_history_backup import read_private

KEY_LABEL = "paired_device_history"
MARKER = "paired-device-history-anchor"
PUBLIC_CORE = "core-identity-fingerprint"
_MAX_BYTES = 24 * 1024
_MAX_GROUPS = 12
_MAX_ROWS = 150
_MAX_LABEL = 60
_MAX_TIMESTAMP = 64
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_ID = re.compile(r"[A-Za-z0-9._-]{1,120}")
_DIGEST = re.compile(r"[a-f0-9]{64}")


def _timestamp(value: object, *, optional: bool) -> bool:
    if value is None:
        return optional
    if not isinstance(value, str) or not 1 <= len(value) <= _MAX_TIMESTAMP:
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except (ValueError, OverflowError):
        return False


def _row(device_id: str, data: Any, was_revoked: Any) -> dict[str, object]:
    if not _ID.fullmatch(device_id) or not isinstance(data, dict):
        raise ValueError("device history")
    label, paired, revoked = (data.get(key) for key in ("label", "paired_at", "revoked_at"))
    if (
        not isinstance(label, str)
        or len(label) > _MAX_LABEL
        or type(was_revoked) is not bool
        or not _timestamp(paired, optional=False)
        or not _timestamp(revoked, optional=True)
    ):
        raise ValueError("device history")
    return {"id": device_id, "label": _CONTROL.sub(" ", label), "paired_at": paired, "revoked_at": revoked, "was_revoked": was_revoked}


def _check_group_devices(rows: list[Any]) -> None:
    """Every device row in one group must be a valid row, with a device id that appears only once in the group."""
    checked = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or not isinstance(device_id := row.get("id"), str)
            or device_id in checked
            or row != _row(device_id, row, row.get("was_revoked"))
        ):
            raise ValueError("device history")
        checked.add(device_id)


def _check_group(entry: Any, seen: set[str]) -> None:
    """One registry group of the history: its shape, digests and devices, and that it is not a repeat of an earlier group."""
    if not isinstance(entry, dict) or set(entry) not in ({"registry", "devices"}, {"registry", "devices", "core_fingerprint"}):
        raise ValueError("device history")
    identity, rows, core = entry["registry"], entry["devices"], entry.get("core_fingerprint")
    if (
        not isinstance(identity, str)
        or not _DIGEST.fullmatch(identity)
        or not isinstance(rows, list)
        or ("core_fingerprint" in entry and (not isinstance(core, str) or not _DIGEST.fullmatch(core)))
        or (not rows and core is None)
    ):
        raise ValueError("device history")
    group = json.dumps(entry, ensure_ascii=True, sort_keys=True)
    if group in seen:
        raise ValueError("device history")
    seen.add(group)
    _check_group_devices(rows)


def _history(encoded: str | None) -> list[dict[str, Any]]:
    if encoded is None:
        return []
    if len(encoded.encode("utf-8")) > _MAX_BYTES:
        raise ValueError("device history")
    value = json.loads(encoded)
    if not isinstance(value, list) or not 1 <= len(value) <= _MAX_GROUPS:
        raise ValueError("device history")
    seen: set[str] = set()
    for entry in value:
        _check_group(entry, seen)
    if sum(len(entry["devices"]) for entry in value) > _MAX_ROWS:
        raise ValueError("device history")
    return value


def _signed_device_keys(clients: dict[str, Any], devices: dict[str, Any]) -> list[str]:
    """Keys of devices whose client is a non-owner signing client in the frozen registry."""
    return [key for key, client in clients.items() if isinstance(client, dict) and client.get("owner") is False and key in devices]


def _core_fingerprint(fingerprint: bytes | None) -> str | None:
    core = fingerprint.decode("ascii") if fingerprint is not None else None
    if core is not None and not _DIGEST.fullmatch(core):
        raise ValueError("device history")
    return core


def _snapshot(data_dir: Path, frozen: Path) -> dict[str, Any] | None:
    raw = read_private(data_dir, "devices.json", _MAX_BYTES, enforce_private=False)
    fingerprint = read_private(data_dir, PUBLIC_CORE, 64, enforce_private=False)
    if raw is None and fingerprint is None:
        return None
    registry = read_private(frozen, "clients.json", _MAX_BYTES)
    devices = json.loads(raw) if raw is not None else {}
    clients = json.loads(registry) if registry is not None else {}
    if not isinstance(devices, dict) or len(devices) > _MAX_ROWS or not isinstance(clients, dict):
        raise ValueError("device history")
    members = _signed_device_keys(clients, devices)
    if (not members and fingerprint is None) or registry is None:
        return None
    core = _core_fingerprint(fingerprint)
    return {
        "registry": hashlib.sha256(registry).hexdigest(),
        "devices": [_row(key, devices[key], clients[key].get("revoked")) for key in sorted(members)],
        **({"core_fingerprint": core} if core is not None else {}),
    }


def merge(data_dir: Path, frozen: Path, older: str | None) -> str | None:
    """Bind the device labels to the frozen signing registry and merge without discarding history."""
    groups = _history(older)
    newest = _snapshot(data_dir, frozen)
    if newest is not None and newest not in groups:
        groups.append(newest)
    if not groups:
        return None
    encoded = json.dumps(groups, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    _history(encoded)
    return encoded


def count(encoded: str | None) -> int | None:
    """Count the devices recorded in an encoded device history, or None when there is no history."""
    if encoded is None:
        return None
    return sum(len(group["devices"]) for group in _history(encoded))


def bind(value: str) -> bytes:
    """Return a digest of a device history value, after checking that it is valid."""
    _history(value)
    return hashlib.sha256(value.encode("utf-8")).hexdigest().encode("ascii")


def retained_value(data_dir: Path, read: Callable[[], str | None]) -> str | None:
    """Return the retained device history value from the private marker, falling back to the reader."""
    marker = read_private(data_dir, MARKER, 64, enforce_private=False)
    if marker is None:
        return None
    value = read()  # do not consult the account-wide item on an unrelated installation
    if value is None or marker != bind(value):
        raise ValueError("device history")
    return value
