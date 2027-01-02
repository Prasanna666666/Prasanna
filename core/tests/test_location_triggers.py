"""UC-037: a location trigger runs only when the owner enabled it, after the permission and battery disclosure; it tells, never acts."""

from __future__ import annotations

import pytest

from atlas_core.errors import CoreError
from atlas_core.location_triggers import DISCLOSURE_VERSION, LocationTriggers, distance_m

HOME = (51.5007, -0.1246)  # a synthetic place
FAR = (51.5155, -0.0922)


def world(on="arrive"):
    t = LocationTriggers()
    t.add("pharmacy", *HOME, 200, on)
    return t


def test_the_disclosure_names_the_permission_and_the_battery_cost():
    text = LocationTriggers.disclosure()
    assert text["version"] == DISCLOSURE_VERSION and "location" in text["permission"] and "battery" in text["battery"]


def test_a_trigger_is_off_and_asks_for_no_location_until_enabled():
    t = world()
    assert t.wants_location() is False
    assert t.fix(*FAR, 20) == [] and t.fix(*HOME, 20) == []


def test_enabling_needs_the_owner_and_the_current_disclosure():
    t = world()
    assert not t.enable("pharmacy", by_owner=False, acknowledged_version=DISCLOSURE_VERSION)
    assert not t.enable("pharmacy", by_owner=True, acknowledged_version=None)
    assert not t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION - 1)
    assert t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION) and t.wants_location()


def test_arriving_fires_once_with_no_place_or_coordinates():
    t = world()
    t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION)
    assert t.fix(*FAR, 20) == []  # first fix only sets where we are
    fired = t.fix(*HOME, 20)
    assert [(n.kind, n.record_id, n.priority) for n in fired] == [("custom", "pharmacy", "normal")]
    assert "51." not in fired[0].dedupe_key
    assert t.fix(*HOME, 20) == []  # still inside: no repeat


def test_leaving_fires_only_for_a_leave_trigger():
    t = world("leave")
    t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION)
    t.fix(*HOME, 20)
    assert [n.record_id for n in t.fix(*FAR, 20)] == ["pharmacy"]
    assert t.fix(*HOME, 20) == []


def test_an_imprecise_fix_is_ignored():
    t = world()
    t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION)
    t.fix(*FAR, 20)
    assert t.fix(*HOME, 5000) == []


def test_a_negative_accuracy_is_refused_and_never_counts_as_precise():
    t = world()
    t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION)
    t.fix(*FAR, 20)
    with pytest.raises(CoreError):
        t.fix(*HOME, -5)
    assert t.fix(*HOME, 20) != []  # the refused fix did not move the trigger state


def test_turning_the_feature_off_disables_everything():
    t = world()
    t.enable("pharmacy", by_owner=True, acknowledged_version=DISCLOSURE_VERSION)
    t.turn_off()
    assert t.wants_location() is False and t.listing()[0]["enabled"] is False
    t.fix(*FAR, 20)
    assert t.fix(*HOME, 20) == []


@pytest.mark.parametrize(
    ("lat", "lon", "radius", "on"), [(91, 0, 200, "arrive"), (0, 0, 50, "arrive"), (0, 0, 200, "linger"), (float("nan"), 0, 200, "arrive")]
)
def test_a_bad_trigger_is_refused(lat, lon, radius, on):
    with pytest.raises(CoreError):
        LocationTriggers().add("x", lat, lon, radius, on)


def test_distance_is_exact_haversine():
    assert distance_m(*HOME, *HOME) == 0.0
    assert round(distance_m(0.0, 0.0, 0.0, 1.0)) == 111195  # one degree of longitude at the equator
