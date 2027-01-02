"""One explicit, short-lived thermostat program. The action gateway remains the only writer."""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .actions import ActionGateway
from .errors import CoreError
from .home_devices import ID

DAYS_ARMED = 7
ACTION = "home.set_heating_target"
MIN_SCHEDULE, MAX_SCHEDULE = 120, 260


def scheduled_slot(zone: str, slots: list[dict[str, int]], now: datetime) -> dict[str, int] | None:
    """Return the schedule slot that is active at a time in a time zone, or None when none is."""
    local = now.astimezone(ZoneInfo(zone))
    midnight = datetime.combine(local.date(), time.min, tzinfo=local.tzinfo)
    next_day = midnight + timedelta(days=1)
    if next_day.astimezone(UTC) - midnight.astimezone(UTC) != timedelta(days=1):
        return None  # no ambiguous or nonexistent civil interval is applied automatically
    minute = local.hour * 60 + local.minute
    return next((row for row in slots if row["weekday"] == local.isoweekday() and row["minute"] == minute), None)


class HeatingSchedule:
    """Heating schedule that arms, stops and ticks a heating device through its slots."""

    def __init__(
        self,
        *,
        gateway: ActionGateway,
        read: Callable[[], dict[str, Any]],
        binding: Callable[[], str | None],
        clock: Callable[[], datetime],
        load: Callable[[], dict[str, Any] | None],
        save: Callable[[dict[str, Any] | None], None],
        owner_is_active: Callable[[str], bool],
    ) -> None:
        self._gateway, self._read, self._binding = gateway, read, binding
        self._clock, self._load, self._save = clock, load, save
        self._owner_is_active = owner_is_active
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        """Return the status of the heating schedule under the lock."""
        with self._lock:
            program = self._load()
            if program is None:
                return {"state": "not_armed"}
            if datetime.fromisoformat(program["expires"]) <= self._clock():
                state = "expired"
            elif not self._authorized(program):
                state = "owner_changed"
            elif program["binding"] != self._binding():
                state = "link_changed"
            else:
                state = "armed"
            return {
                "state": state,
                "device": program["device"],
                "zone": program["zone"],
                "slots": program["slots"],
                "program_id": program["id"],
                "expires": program["expires"],
                "last_result": program.get("last_result", "none"),
            }

    def _authorized(self, program: dict[str, Any]) -> bool:
        owner = program.get("owner")
        return isinstance(owner, str) and self._owner_is_active(owner)

    def stop(self, expected: str, *, owner: str) -> dict[str, Any]:
        """Stop the heating schedule when the expected state matches and the owner is the one who set it."""
        with self._lock:
            if not self._owner_is_active(owner):
                raise CoreError("forbidden")
            program = self._load()
            if program is not None and program["id"] != expected:
                raise CoreError("conflict")
            self._save(None)
            return {"state": "not_armed"}

    def arm(self, request: dict[str, Any], *, owner: str) -> dict[str, Any]:
        """Arm a heating schedule for a device from the request, validating its slots and zone."""
        device, version, zone, slots = (request[key] for key in ("device", "version", "zone", "slots"))
        try:
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise CoreError("invalid_request") from None
        if not ID.fullmatch(device) or len({(p["weekday"], p["minute"]) for p in slots}) != len(slots):
            raise CoreError("invalid_request")
        if any(not MIN_SCHEDULE <= p["target"] <= MAX_SCHEDULE for p in slots):
            raise CoreError("invalid_request")
        with self._lock:
            if not self._owner_is_active(owner):
                raise CoreError("forbidden")
            if self._load() is not None:
                raise CoreError("conflict")  # explicitly stop any earlier program before arming another
            binding = self._binding()
            live = self._device(self._read, device) if binding else None
            if live is None or live["version"] != version or self._binding() != binding:
                raise CoreError("conflict")
            if not self._owner_is_active(owner):
                raise CoreError("forbidden")
            now = self._clock().astimezone(UTC)
            self._save(
                {
                    "id": secrets.token_hex(16),
                    "device": device,
                    "zone": zone,
                    "slots": slots,
                    "binding": binding,
                    "owner": owner,
                    "armed": now.isoformat(),
                    "expires": (now + timedelta(days=DAYS_ARMED)).isoformat(),
                }
            )
            return self.status()

    @staticmethod
    def _device(read: Callable[[], dict[str, Any]], device: str) -> dict[str, Any] | None:
        return next((row for row in read().get("devices", []) if row["id"] == device and row["can_change"]), None)

    def tick(self) -> None:
        """Advance the heating schedule once, applying the slot that is due."""
        with self._lock:
            program = self._load()
            if program is None or not self._authorized(program) or self._binding() != program["binding"]:
                return
            now = self._clock().astimezone(UTC)
            rounded = now.replace(second=0, microsecond=0)
            if rounded <= datetime.fromisoformat(program["armed"]) or now >= datetime.fromisoformat(program["expires"]):
                return
            slot = scheduled_slot(program["zone"], program["slots"], now)
            previous_occurrence = program.get("last")
            if slot is None or (previous_occurrence is not None and previous_occurrence >= rounded.isoformat()):
                return
            # Reserve the exact occurrence before any effect; an uncertain result is never retried.
            self._save({**program, "last": rounded.isoformat(), "last_result": "unconfirmed"})
            result = self._apply(program, slot["target"], rounded)
            self._save({**program, "last": rounded.isoformat(), "last_result": result})

    def _apply(self, program: dict[str, Any], value: int, scheduled: datetime) -> str:
        row = self._device(self._read, program["device"])
        if (
            row is None
            or not self._authorized(program)
            or self._binding() != program["binding"]
            or self._clock().astimezone(UTC).replace(second=0, microsecond=0) != scheduled
        ):
            return "not_performed"
        if row["target_tenths_c"] == value:
            return "already_at_target"
        token = hashlib.sha256(f"{program['armed']}:{scheduled.isoformat()}:{program['device']}".encode()).hexdigest()
        payload = {
            "id": row["id"],
            "version": row["version"],
            "target_tenths_c": value,
            "expected_tenths_c": row["target_tenths_c"],
            "scheduled_link": program["binding"],
            "scheduled_owner": program["owner"],
        }
        outcome = self._gateway.propose(
            ACTION,
            payload,
            origin="owner_policy",
            idempotency_key="weekly-heat-" + token,
            dispatch_condition=lambda: self._authorized(program),
        )
        return "confirmed" if outcome.status == "done" else ("unconfirmed" if outcome.code == "outcome_unknown" else "not_performed")
