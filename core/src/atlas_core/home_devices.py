"""Typed bridge values for thermostat state and reversible exact setpoint changes."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from .home_energy import EnergyReportError, _instant

ID = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
VERSION = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")
MAX_DEVICES = 24
MIN_TENTHS, MAX_TENTHS = 50, 350
FRESHNESS = timedelta(minutes=5)


def _matches(value: Any, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def setpoint(value: Any) -> bool:
    """Report whether a value is a whole temperature in tenths of a degree within the allowed range."""
    return type(value) is int and MIN_TENTHS <= value <= MAX_TENTHS


def states(raw: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Return the device states from a raw report, validated and timestamped."""
    if set(raw) != {"devices"} or not isinstance(raw["devices"], list) or len(raw["devices"]) > MAX_DEVICES:
        raise EnergyReportError("invalid_device_state")
    found: set[str] = set()
    result = []
    for item in raw["devices"]:
        if not isinstance(item, dict) or set(item) != {"id", "version", "mode", "target_tenths_c", "observed_at"}:
            raise EnergyReportError("invalid_device_state")
        identity = item["id"]
        if not _matches(identity, ID) or identity in found or not _matches(item["version"], VERSION):
            raise EnergyReportError("invalid_device_state")
        if item["mode"] not in ("heating", "off", "unknown") or not setpoint(item["target_tenths_c"]):
            raise EnergyReportError("invalid_device_state")
        stamp = _instant(item["observed_at"])
        if stamp > now:
            raise EnergyReportError("invalid_device_state")
        found.add(identity)
        result.append({**item, "can_change": stamp >= now - FRESHNESS and item["mode"] == "heating", "observed_at": stamp.isoformat()})
    return result


def accepts(payload: dict[str, Any]) -> bool:
    """Report whether a payload has the fields a device command needs."""
    return (
        set(payload) - {"scheduled_link", "scheduled_owner"} == {"id", "version", "target_tenths_c", "expected_tenths_c"}
        and ("scheduled_link" in payload) == ("scheduled_owner" in payload)
        and ("scheduled_link" not in payload or (_matches(payload["scheduled_link"], VERSION) and _matches(payload["scheduled_owner"], VERSION)))
        and _matches(payload["id"], ID)
        and _matches(payload["version"], VERSION)
        and setpoint(payload["target_tenths_c"])
        and setpoint(payload["expected_tenths_c"])
        and payload["target_tenths_c"] != payload["expected_tenths_c"]
    )


def receipt(payload: dict[str, Any], reply: dict[str, Any]) -> dict[str, Any] | None:
    """Build the receipt for a device command from the payload and the device reply, or None if it is not confirmed."""
    if (
        reply.get("done") is not True
        or reply.get("id") != payload["id"]
        or not _matches(reply.get("version"), VERSION)
        or reply.get("version") == payload["version"]
        or reply.get("target_tenths_c") != payload["target_tenths_c"]
        or reply.get("previous_tenths_c") != payload["expected_tenths_c"]
        or type(reply["target_tenths_c"]) is not int
        or type(reply["previous_tenths_c"]) is not int
    ):
        return None
    return {"id": payload["id"], "version": reply["version"], "expected_tenths_c": payload["target_tenths_c"], "target_tenths_c": payload["expected_tenths_c"]}
