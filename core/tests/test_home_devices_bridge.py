"""Typed bridge values for thermostat state and setpoint changes (atlas_core.home_devices)."""

from datetime import UTC, datetime, timedelta

import pytest

from atlas_core.home_devices import accepts, receipt, setpoint, states
from atlas_core.home_energy import EnergyReportError

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def device(**over):
    item = {"id": "hall", "version": "v1", "mode": "heating", "target_tenths_c": 205, "observed_at": NOW.isoformat()}
    item.update(over)
    return item


def payload(**over):
    item = {"id": "hall", "version": "v1", "target_tenths_c": 210, "expected_tenths_c": 205}
    item.update(over)
    return item


def test_setpoints_are_integers_in_the_allowed_tenths_range():
    assert setpoint(50) and setpoint(350) and setpoint(205)
    assert not setpoint(49) and not setpoint(351)
    assert not setpoint(20.5) and not setpoint(True)


def test_states_report_a_fresh_heating_device_as_changeable():
    [item] = states({"devices": [device()]}, NOW)
    assert item["can_change"] is True
    assert item["observed_at"] == NOW.isoformat()


def test_states_report_a_stale_device_as_not_changeable():
    old = (NOW - timedelta(minutes=10)).isoformat()
    [item] = states({"devices": [device(observed_at=old)]}, NOW)
    assert item["can_change"] is False


def test_states_refuse_duplicate_ids_and_future_readings():
    with pytest.raises(EnergyReportError):
        states({"devices": [device(), device()]}, NOW)
    with pytest.raises(EnergyReportError):
        states({"devices": [device(observed_at=(NOW + timedelta(minutes=1)).isoformat())]}, NOW)


def test_accepts_a_change_only_when_target_differs_from_expected():
    assert accepts(payload())
    assert not accepts(payload(target_tenths_c=205))
    assert not accepts(payload(extra="field"))


def test_a_scheduled_link_needs_its_owner_marker_too():
    assert accepts(payload(scheduled_link="link1", scheduled_owner="owner1"))
    assert not accepts(payload(scheduled_link="link1"))


def test_a_done_reply_with_the_new_version_gives_a_receipt():
    reply = {"done": True, "id": "hall", "version": "v2", "target_tenths_c": 210, "previous_tenths_c": 205}
    assert receipt(payload(), reply) == {"id": "hall", "version": "v2", "expected_tenths_c": 210, "target_tenths_c": 205}


def test_a_reply_that_did_not_complete_gives_no_receipt():
    reply = {"done": False, "id": "hall", "version": "v2", "target_tenths_c": 210, "previous_tenths_c": 205}
    assert receipt(payload(), reply) is None
