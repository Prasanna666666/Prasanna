"""Location triggers (UC-037): a reminder that fires on arriving at or leaving a place, only when the owner has enabled it, with the
permission and battery implications disclosed first.

* **Off by default; enabling is the owner's, after the disclosure.** `disclosure()` returns the plain-language text about the location
  permission and battery use, with a version. `enable` succeeds only for the owner and only with that exact disclosure version
  acknowledged; a changed disclosure needs a new acknowledgement.
* **Nothing is tracked while nothing is enabled.** `wants_location()` is False when no trigger is enabled, so the device asks for no
  location at all; with the feature turned off every trigger is disabled.
* **A trigger tells, it never acts.** A fix inside or outside a place gives a watchers.Notification (kind `custom`, a record id, no
  place name or coordinates), once per crossing; a fix less accurate than the place's radius is ignored. No location is stored.

Distances use the haversine formula on a sphere of radius 6,371,008.8 m (deterministic; no model)."""

from __future__ import annotations

import math
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from .errors import CoreError
from .watchers import Notification

EARTH_RADIUS_M = 6_371_008.8
MIN_RADIUS_M, MAX_RADIUS_M = 100.0, 5_000.0
MAX_TRIGGERS = 20
DISCLOSURE_VERSION = 2
DISCLOSURE = {
    "version": DISCLOSURE_VERSION,
    "permission": "Atlas asks your browser for this device's location only while a place reminder is on and the Settings page is open; your browser asks your permission. You can turn this off at any time in your browser or here.",
    "battery": "While the Settings page is open with a reminder on, the browser keeps watching this device's position, which uses extra battery.",
    "kept": "Atlas keeps no record of where you have been; only whether you are inside each place you set.",
}


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the great-circle distance in metres between two points given in degrees."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


@dataclass(frozen=True)
class Trigger:
    """A location trigger: its ID, centre point, radius and whether it fires on arrival or leaving."""

    trigger_id: str
    lat: float
    lon: float
    radius_m: float
    on: str  # arrive | leave
    enabled: bool = False
    inside: bool | None = None  # unknown until the first fix
    notice_grant: str | None = None  # an enable session, never sent or persisted with a position


def _coordinate(value: Any, limit: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or abs(value) > limit:
        raise CoreError("invalid_request")
    return float(value)


class LocationTriggers:
    """Store of location triggers, with the owner's consent to use location."""

    def __init__(self) -> None:
        self._triggers: dict[str, Trigger] = {}
        self._acknowledged: int | None = None
        self._fired = 0
        self._run = secrets.token_hex(8)  # keeps a crossing after a restart distinct from one already delivered
        self._added = 0
        self._lock = threading.Lock()

    @staticmethod
    def disclosure() -> dict[str, Any]:
        """Return the disclosure text for location use, unchanged from the built-in version."""
        return dict(DISCLOSURE)

    def add(self, trigger_id: str, lat: float, lon: float, radius_m: float, on: str) -> Trigger:
        """Add a location trigger with its centre, radius and direction, after validating each value."""
        if not trigger_id or on not in {"arrive", "leave"}:
            raise CoreError("invalid_request")
        radius = _coordinate(radius_m, MAX_RADIUS_M)
        if radius < MIN_RADIUS_M:
            raise CoreError("invalid_request")
        trigger = Trigger(trigger_id, _coordinate(lat, 90.0), _coordinate(lon, 180.0), radius, on)
        with self._lock:
            if trigger_id in self._triggers:
                raise CoreError("conflict")
            if len(self._triggers) >= MAX_TRIGGERS:
                raise CoreError("conflict")
            self._triggers[trigger_id] = trigger
        return trigger

    def enable(self, trigger_id: str, *, by_owner: bool, acknowledged_version: int | None) -> bool:
        """Enable a trigger when the owner has acknowledged the current disclosure version."""
        with self._lock:
            trigger = self._triggers.get(trigger_id)
            if not by_owner or trigger is None or acknowledged_version != DISCLOSURE_VERSION:
                return False
            self._acknowledged = acknowledged_version
            self._triggers[trigger_id] = replace(trigger, enabled=True, inside=None, notice_grant=secrets.token_urlsafe(24))
            return True

    def disable(self, trigger_id: str) -> None:
        """Disable a trigger by its ID."""
        with self._lock:
            trigger = self._triggers.get(trigger_id)
            if trigger is not None:
                self._triggers[trigger_id] = replace(trigger, enabled=False, inside=None, notice_grant=None)

    def turn_off(self) -> None:
        """The owner turns the feature off: every trigger is disabled and the acknowledgement is withdrawn."""
        with self._lock:
            self._triggers = {k: replace(t, enabled=False, inside=None, notice_grant=None) for k, t in self._triggers.items()}
            self._acknowledged = None

    def wants_location(self) -> bool:
        """Report whether any enabled trigger needs the location."""
        with self._lock:
            return self._acknowledged == DISCLOSURE_VERSION and any(t.enabled for t in self._triggers.values())

    def permits_notice(self, trigger_id: str, grant: str | None) -> bool:
        """A crossing belongs only to the same continuously enabled session, including held notices."""
        with self._lock:
            trigger = self._triggers.get(trigger_id)
            return bool(self._acknowledged == DISCLOSURE_VERSION and trigger and trigger.enabled and grant and trigger.notice_grant == grant)

    def fix(self, lat: float, lon: float, accuracy_m: float) -> list[Notification]:
        """A location fix from the device. Returns the notifications for crossings; the fix itself is not kept."""
        lat, lon, accuracy = _coordinate(lat, 90.0), _coordinate(lon, 180.0), _coordinate(accuracy_m, 1e7)
        if accuracy < 0:
            raise CoreError("invalid_request")  # an accuracy radius cannot be negative
        out: list[Notification] = []
        with self._lock:
            if self._acknowledged != DISCLOSURE_VERSION:
                return []
            for key, trigger in list(self._triggers.items()):
                if not trigger.enabled or accuracy > trigger.radius_m:
                    continue
                inside = distance_m(lat, lon, trigger.lat, trigger.lon) <= trigger.radius_m
                crossed = trigger.inside is not None and trigger.inside != inside
                self._triggers[key] = replace(trigger, inside=inside)
                if crossed and (inside if trigger.on == "arrive" else not inside):
                    self._fired += 1
                    out.append(
                        Notification(
                            "custom", trigger.trigger_id, "normal", f"location:{self._run}:{trigger.trigger_id}:{self._fired}", grant_id=trigger.notice_grant
                        )
                    )
        return out

    def status(self) -> dict[str, Any]:
        """Return the location trigger status with the disclosure version and the trigger list."""
        return {"disclosure_version": DISCLOSURE_VERSION, "wants_location": self.wants_location(), "triggers": self.listing()}

    def configure(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """One owner change from the Core route (the body has already matched LocationTriggerSettings)."""
        if not owner_active():
            raise CoreError("forbidden")
        action = body["action"]
        if action == "turn_off":
            self.turn_off()
        elif action == "add":
            with self._lock:
                self._added += 1
                trigger_id = f"place{self._added}"
            self.add(trigger_id, body["lat"], body["lon"], body["radius_m"], body["on"])
        elif action == "disable":
            self.disable(body["id"])
        elif not self.enable(body["id"], by_owner=True, acknowledged_version=body.get("acknowledged_version")):
            raise CoreError("invalid_request")
        return self.status()

    def listing(self) -> list[dict[str, Any]]:
        """Return the list of location triggers."""
        with self._lock:
            return [
                {"id": t.trigger_id, "on": t.on, "radius_m": t.radius_m, "enabled": t.enabled}
                for t in sorted(self._triggers.values(), key=lambda t: t.trigger_id)
            ]


__all__ = ["DISCLOSURE", "DISCLOSURE_VERSION", "LocationTriggers", "Trigger", "distance_m"]
