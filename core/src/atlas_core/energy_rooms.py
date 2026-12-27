"""UC-052: owner-reviewed meter/room associations in the existing encrypted workspace store.

A room is an owner label, never a provider claim or a sum of possibly overlapping meters. A changed bridge identity holds earlier associations.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

from .energy_analysis import report_evidence
from .errors import CoreError
from .home_energy import MAX_METERS, EnergyReportError

WORKSPACE = "energy_rooms"
MAX_ROOM_LABEL_LENGTH = 60
MIN_PRINTABLE = 32
MAX_HELD_LINKS = 32


class Store(Protocol):
    """Store that keeps the household state with a revision for safe writes."""

    def household(self, name: str) -> tuple[int, dict[str, Any] | None]:
        """Return the revision and state of the household workspace."""
        ...

    def save_household(self, name: str, expected: int, state: dict[str, Any], owner_active: Callable[[], bool]) -> int | None:
        """Save the household state if the expected revision still matches and the owner is active."""
        ...


class EnergyRooms:
    """Energy rooms workspace that reads and changes the household energy view."""

    def __init__(self, store: Store, binding: Callable[[], str | None], report: Callable[[], dict[str, Any]], today: Callable[[], date]) -> None:
        self._store, self._binding, self._report, self._today = store, binding, report, today

    @staticmethod
    def _review(binding: str, revision: int) -> str:
        return hashlib.sha256(f"{binding}:{revision}:energy-room-review".encode()).hexdigest()

    @staticmethod
    def _history(state: dict[str, Any] | None, binding: str) -> list[dict[str, Any]]:
        """Keep old reviewed labels independently of active labels; never restore them implicitly."""
        prior = list((state or {}).get("held", []))
        if state is not None and state.get("binding") != binding and state.get("assignments"):
            prior.append({"binding": state["binding"], "assignments": list(state["assignments"])})
        return prior

    def read(self) -> dict[str, Any]:
        """Read the energy rooms view for the household with its binding and revision."""
        revision, state = self._store.household(WORKSPACE)
        binding = self._binding()
        if binding is None:
            return {"revision": revision, "state": "unavailable", "review": None, "assignments": [], "held_assignments": []}
        current = state is None or state.get("binding") == binding
        # A recorded switch keeps the new bridge unreviewed until the owner saves a review for it.
        ready = current and not (state or {}).get("unreviewed_switch")
        return {
            "revision": revision,
            "state": "ready" if ready else "review_required",
            "review": self._review(binding, revision),
            "assignments": (state or {}).get("assignments", []) if ready else [],
            "held_assignments": [
                {**row, "link_version": hashlib.sha256(group["binding"].encode()).hexdigest()}
                for group in self._history(state, binding)
                for row in group["assignments"]
            ],
        }

    def observe(self) -> None:
        """Record a bridge switch when it is seen: the earlier labels move to held history under their own identity, so returning to them later needs review."""
        binding = self._binding()
        if binding is None:
            return
        revision, state = self._store.household(WORKSPACE)
        if state is None or state.get("binding") == binding or not state.get("assignments"):
            return
        self._store.save_household(
            WORKSPACE,
            revision,
            {"binding": binding, "assignments": [], "held": self._history(state, binding), "unreviewed_switch": True},
            lambda: self._binding() == binding,
        )

    def _fresh_evidence(self, binding: Any) -> Any:
        """A fresh read of the meter report that must still match the permitted connection, or the request is denied."""
        try:
            evidence = report_evidence(self._report())
        except EnergyReportError:
            evidence = None
        if evidence is None or self._binding() != binding:
            raise CoreError("source_denied")
        return evidence

    @staticmethod
    def _check_target(op: str, device: str, rows: list[dict[str, Any]], evidence: Any) -> None:
        """A removal needs an existing assignment for the device; an assignment needs the meter to exist on the permitted connection."""
        if op == "remove":
            if not any(row["device"] == device for row in rows):
                raise CoreError("not_found")
        elif f"device:{device}" not in {meter.identity for meter in evidence.meters}:
            raise CoreError("conflict")

    def _with_meter(self, rows: list[dict[str, Any]], device: str, room: str) -> list[dict[str, Any]]:
        """The rows with this device assigned to the room: the label is checked, its casing matches an existing room, and the meter limit holds."""
        room = " ".join(room.split())
        if not room or len(room) > MAX_ROOM_LABEL_LENGTH or any(ord(char) < MIN_PRINTABLE for char in room) or len(rows) >= MAX_METERS:
            raise CoreError("invalid_request")
        # Room label casing is consistent when adding another meter to the same owner-reviewed room.
        room = next((row["room"] for row in rows if row["room"].casefold() == room.casefold()), room)
        return [*rows, {"device": device, "room": room, "reviewed_on": self._today().isoformat()}]

    def _check_request(self, body: dict[str, Any], revision: int, binding: str) -> None:
        """The request must be owner-reviewed, name a known operation and carry its fields, and match the current revision and review."""
        required = ("revision", "review", "device") + (("room",) if body.get("op") == "assign" else ())
        if body.get("reviewed") is not True or body.get("op") not in ("assign", "remove") or any(key not in body for key in required):
            raise CoreError("invalid_request")
        if type(body["revision"]) is not int or body["revision"] != revision or body["review"] != self._review(binding, revision):
            raise CoreError("conflict")

    def change(self, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Change the energy rooms view of the household if the revision and owner check allow it."""
        revision, state = self._store.household(WORKSPACE)
        binding = self._binding()
        if not owner_active() or binding is None:
            raise CoreError("source_denied")
        self._check_request(body, revision, binding)
        # A fresh read confirms that this exact meter exists on the currently permitted connection.
        evidence = self._fresh_evidence(binding)
        device = body["device"]
        current = state is None or state.get("binding") == binding
        rows = list((state or {}).get("assignments", [])) if current else []
        held = self._history(state, binding)
        if len(held) > MAX_HELD_LINKS:
            raise CoreError("conflict")  # never silently discard previous owner-reviewed associations
        self._check_target(body["op"], device, rows, evidence)
        rows = [row for row in rows if row["device"] != device]
        if body["op"] == "assign":
            rows = self._with_meter(rows, device, body["room"])
        saved = self._store.save_household(
            WORKSPACE,
            revision,
            {"binding": binding, "assignments": sorted(rows, key=lambda row: row["device"]), "held": held},
            lambda: owner_active() and self._binding() == binding,
        )
        if saved is None:
            raise CoreError("conflict")
        return self.read()
