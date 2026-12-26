"""Portable owner-signed thermostat-program checks with a simulated bridge."""

from datetime import UTC, datetime

from test_first_use_workflow import _api
from test_home_devices import Bridge
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets
from atlas_core.heating_schedule import scheduled_slot

ROUTE = "/v1/home/heating-schedule"
CONNECT = "/v1/connectors/home/connect"
DISCONNECT = "/v1/connectors/home/disconnect"
LINK = {"fields": {"address": "https://example.invalid", "token": "fake"}}
REFERENCE = datetime(2026, 12, 17, 18, 30, 0, tzinfo=UTC)  # 19:30 Thursday CET


def _arm_request(version="1"):
    return {"device": "living", "version": version, "zone": "Europe/Amsterdam", "slots": [
        {"weekday": 4, "minute": 19 * 60 + 31, "target": 215},
        {"weekday": 4, "minute": 19 * 60 + 32, "target": 200},
        {"weekday": 4, "minute": 19 * 60 + 33, "target": 210},
        {"weekday": 4, "minute": 19 * 60 + 35, "target": 220},
    ]}  # fmt: skip


def test_program_stays_idle_until_armed_and_cannot_replay_after_restart(tmp_path):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    world.clock.now = REFERENCE
    bridge.clock = world.clock
    try:
        core = world.build()
        call = _api(world, core)
        call("POST", CONNECT, LINK)
        assert call("GET", ROUTE) == {"state": "not_armed"}
        assert call("POST", ROUTE, _arm_request(), status=401, signed=False)["code"] == "unauthenticated"
        assert call("POST", ROUTE, _arm_request("outdated"), status=409)["code"] == "conflict"
        state = call("POST", ROUTE, _arm_request())
        assert state["state"] == "armed" and state["device"] == "living"
        assert call("POST", ROUTE, _arm_request(), status=409)["code"] == "conflict"
        core.tick()
        assert bridge.applied == 0
        world.clock.advance(60)
        core.tick()
        assert bridge.applied == 1 and bridge.target == 215
        assert call("GET", ROUTE)["last_result"] == "confirmed"

        core.close()
        core = world.build()
        core.connectors.verify_all()  # startup authenticates the unchanged link before actions resume
        call = _api(world, core)
        core.tick()
        assert call("GET", ROUTE)["program_id"] == state["program_id"]
        assert bridge.applied == 1

        world.clock.advance(120)  # Core was down at :32. Never replay that occurrence.
        core.tick()
        assert bridge.applied == 2 and bridge.target == 210
        world.clock.advance(-60)
        core.tick()
        assert bridge.applied == 2
        world.clock.advance(180)
        assert call("POST", ROUTE + "/stop", {"program_id": "f" * 32}, status=409)["code"] == "conflict"
        assert call("POST", ROUTE + "/stop", {"program_id": state["program_id"]})["state"] == "not_armed"
        core.tick()
        assert bridge.applied == 2
    finally:
        world.close()


def test_program_cannot_change_device_after_reconnect(tmp_path):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    world.clock.now = REFERENCE
    bridge.clock = world.clock
    try:
        core = world.build()
        call = _api(world, core)
        call("POST", CONNECT, LINK)
        call("POST", ROUTE, _arm_request())
        call("POST", DISCONNECT, {})
        call("POST", CONNECT, LINK)
        assert call("GET", ROUTE)["state"] == "link_changed"
        world.clock.advance(60)
        core.tick()
        assert bridge.applied == 0
    finally:
        world.close()


def test_clock_change_days_are_not_automatically_applied():
    slots = [{"weekday": 7, "minute": 150, "target": 210}]
    assert scheduled_slot("Europe/Amsterdam", slots, datetime(2026, 10, 25, 0, 30, tzinfo=UTC)) is None
    assert scheduled_slot("Europe/Amsterdam", slots, datetime(2026, 10, 25, 1, 30, tzinfo=UTC)) is None
    assert scheduled_slot("Europe/Amsterdam", slots, datetime(2026, 11, 1, 1, 30, tzinfo=UTC)) == slots[0]


def test_scheduled_thermostat_write_refuses_a_lost_owner_even_during_last_bridge_read(tmp_path, monkeypatch):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    world.clock.now = REFERENCE
    bridge.clock = world.clock
    try:
        core = world.build()
        own = _api(world, core)
        own("POST", CONNECT, LINK)
        assert own("POST", ROUTE, _arm_request())["state"] == "armed"
        read = bridge.read
        count = 0

        def revoke_on_final_read(scope, credentials):
            nonlocal count
            response = read(scope, credentials)
            count += 1
            if count == 2:
                world.clients.revoke("client-mac-0001")
            return response

        monkeypatch.setattr(bridge, "read", revoke_on_final_read)
        world.clock.advance(60)
        core.tick()
        assert count == 2 and bridge.applied == 0 and bridge.target == 190
        assert core.heating_schedule.status()["state"] == "owner_changed"
        world.clock.advance(60)
        core.tick()
        assert count == 2 and bridge.applied == 0
    finally:
        world.close()


def test_legacy_program_without_a_reviewing_owner_cannot_run_and_can_be_stopped(tmp_path):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    world.clock.now = REFERENCE
    bridge.clock = world.clock
    try:
        core = world.build()
        own = _api(world, core)
        own("POST", CONNECT, LINK)
        current = own("POST", ROUTE, _arm_request())
        legacy = core.edits.read_heating_program()
        legacy.pop("owner")
        core.edits.write_heating_program(legacy)
        world.clock.advance(60)
        core.tick()
        assert bridge.applied == 0 and own("GET", ROUTE)["state"] == "owner_changed"
        assert own("POST", ROUTE + "/stop", {"program_id": current["program_id"]})["state"] == "not_armed"
    finally:
        world.close()


def test_stopping_saved_program_while_offline_prevents_any_later_effect(tmp_path):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    world.clock.now = REFERENCE
    bridge.clock = world.clock
    try:
        core = world.build()
        own = _api(world, core)
        own("POST", CONNECT, LINK)
        armed = own("POST", ROUTE, _arm_request())
        own("POST", DISCONNECT, {})
        assert own("GET", ROUTE)["state"] == "link_changed"
        assert own("POST", ROUTE + "/stop", {"program_id": armed["program_id"]})["state"] == "not_armed"
        own("POST", CONNECT, LINK)
        world.clock.advance(60)
        core.tick()
        assert bridge.applied == 0
    finally:
        world.close()
