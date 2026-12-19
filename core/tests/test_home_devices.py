"""The signed owner thermostat path uses exact bridge state; no real device involved."""

from datetime import timedelta

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets


class Bridge:
    def __init__(self):
        self.version = 1
        self.target = 190
        self.applied = 0
        self.offset = 0

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        assert scope == "device_state"
        return {"devices": [{
            "id": "living", "version": str(self.version), "mode": "heating",
            "target_tenths_c": self.target, "observed_at": (self.clock() - timedelta(seconds=self.offset)).isoformat(),
        }]}  # fmt: skip

    def act(self, name, payload, credentials):
        assert name == "set_heating_target" and payload["id"] == "living"
        if str(self.version) != payload["version"] or self.target != payload["expected_tenths_c"]:
            return {"done": False}
        before = self.target
        self.target = payload["target_tenths_c"]
        self.version += 1
        self.applied += 1
        return {"done": True, "id": "living", "version": str(self.version), "target_tenths_c": self.target, "previous_tenths_c": before}


def test_signed_owner_can_set_and_undo_exact_fresh_thermostat_state(tmp_path):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    bridge.clock = world.clock
    try:
        core = world.build()
        call = _api(world, core)
        assert call("GET", "/v1/home/devices") == {"state": "not_connected", "devices": []}
        assert call("GET", "/v1/home/devices", status=401, signed=False)["code"] == "unauthenticated"
        call("POST", "/v1/connectors/home/connect", {"fields": {"address": "https://example.invalid", "token": "fake"}})
        (row,) = call("GET", "/v1/home/devices")["devices"]
        assert row["can_change"] and row["target_tenths_c"] == 190 and bridge.applied == 0

        def set_target(key, **changes):
            return call("POST", "/v1/actions", {
                "action": "home.set_heating_target", "idempotency_key": key,
                "payload": {"id": "living", "version": str(bridge.version), "expected_tenths_c": 190, "target_tenths_c": 215, **changes},
            })  # fmt: skip

        assert set_target("invalid-choice", target_tenths_c=450)["status"] != "done"
        assert set_target("wrong-version", version="old")["status"] != "done"
        bridge.offset = 301
        assert call("GET", "/v1/home/devices")["devices"][0]["can_change"] is False
        assert set_target("stale-reading")["status"] != "done"
        assert bridge.applied == 0
        bridge.offset = 0
        applied = set_target("exact-first-choice")
        assert applied["status"] == "done" and bridge.target == 215 and bridge.applied == 1
        restored = call("POST", "/v1/actions/undo", {"action_id": applied["action_id"]})
        assert restored["status"] == "done" and restored["code"] == "undone" and bridge.target == 190 and bridge.applied == 2
        another = set_target("exact-second-choice")
        assert another["status"] == "done" and bridge.applied == 3
        bridge.target = 220
        bridge.version += 1
        stale_undo = call("POST", "/v1/actions/undo", {"action_id": another["action_id"]})
        assert stale_undo["status"] != "done" and bridge.target == 220 and bridge.applied == 3
    finally:
        world.close()
