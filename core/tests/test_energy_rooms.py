"""UC-052 owner-reviewed room associations, invalid editor input and held history (synthetic only)."""

from datetime import date

import pytest

from atlas_core.energy_rooms import EnergyRooms
from atlas_core.errors import CoreError


class Store:
    def __init__(self):
        self.revision = 0
        self.state = None

    def household(self, _name):
        return self.revision, self.state

    def save_household(self, _name, expected, state, active):
        assert expected == self.revision and active()
        self.revision += 1
        self.state = state
        return self.revision


def report():
    meter = {
        "measured_wh": 1000,
        "estimated_wh": 0,
        "measured_seconds": 86400,
        "estimated_seconds": 0,
        "missing_seconds": 0,
        "measured_days": [{"day": "2026-12-16", "energy_wh": 1000}],
    }
    return {
        "status": "available",
        "summary": {"starts_at": "2026-12-16T00:00:00+00:00", "ends_at": "2026-12-17T00:00:00+00:00", **meter, "devices": [{"id": "living", **meter}]},
    }


def test_invalid_room_edit_refused_and_previous_bridge_labels_survive_new_mapping():
    store = Store()
    binding = ["link-one"]
    rooms = EnergyRooms(store, lambda: binding[0], report, lambda: date(2026, 12, 17))
    current = rooms.read()
    body = {"revision": current["revision"], "review": current["review"], "device": "living", "room": "Living", "reviewed": True, "op": "assign"}
    first = rooms.change(body, lambda: True)
    for op in ("", "other", None):
        with pytest.raises(CoreError) as error:
            rooms.change(body | {"revision": first["revision"], "review": first["review"], "op": op}, lambda: True)
        assert error.value.code == "invalid_request" and rooms.read() == first

    binding[0] = "link-two"
    held = rooms.read()
    assert held["state"] == "review_required" and held["assignments"] == []
    assert [row["room"] for row in held["held_assignments"]] == ["Living"]
    changed = rooms.change(body | {"revision": held["revision"], "review": held["review"], "room": "Kitchen"}, lambda: True)
    assert [row["room"] for row in changed["assignments"]] == ["Kitchen"]
    assert changed["held_assignments"] == held["held_assignments"]
    assert EnergyRooms(store, lambda: binding[0], report, date.today).read() == changed
    assert store.state["held"][0]["binding"] == "link-one"


@pytest.mark.parametrize("missing", ["revision", "review", "device", "room"])
def test_a_request_missing_a_key_is_invalid_request_not_an_internal_error(missing):
    """UC-052: a malformed owner request is refused with invalid_request whatever key is absent."""
    store = Store()
    rooms = EnergyRooms(store, lambda: "link-one", report, lambda: date(2026, 12, 17))
    current = rooms.read()
    body = {"revision": current["revision"], "review": current["review"], "device": "living", "room": "Living", "reviewed": True, "op": "assign"}
    del body[missing]
    with pytest.raises(CoreError) as error:
        rooms.change(body, lambda: True)
    assert error.value.code == "invalid_request"
