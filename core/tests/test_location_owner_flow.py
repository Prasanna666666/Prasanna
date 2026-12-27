"""Ordinary owner place reminders, using synthetic positions and no device/location service."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from datetime import UTC, datetime

import atlas_setup_web
import pytest
from test_app import World
from test_first_use_workflow import CLIENT, SETUP_CODE, _api
from test_web_second_independent_workspaces import LocalSite

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.location_triggers import DISCLOSURE_VERSION

ROUTE = "/v1/location-triggers"
HOME = {"lat": 1.2345, "lon": 2.3456, "accuracy_m": 10}
AWAY = {"lat": 2.1234, "lon": 3.2345, "accuracy_m": 10}
ADD = {"action": "add", "lat": HOME["lat"], "lon": HOME["lon"], "radius_m": 200, "on": "arrive"}
ENABLE = {"action": "enable", "id": "place1", "acknowledged_version": DISCLOSURE_VERSION}


def _enrol(owner, core):
    public_key = base64.b64encode(owner.key.public_key().public_bytes_raw()).decode()
    _api(owner, core)(
        "POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False
    )


class SignedLocalLink:
    """The actual signed Core request handler; no Unix transport or real device is required."""

    def __init__(self, owner, core):
        self.owner, self.core = owner, core

    def _call(self, method, path, body=None):
        data = b"" if body is None else json.dumps(body).encode()
        headers = sign_request(self.owner.key, CLIENT, method, path, data, self.owner.clock(), version="1.1")
        reply = self.core.api.handle(Request(method, path, headers, data))
        return json.loads(reply.body) if reply.status == 200 else None

    def fetch(self, path):
        return self._call("GET", path)

    def post(self, path, body):
        return self._call("POST", path, body)


def test_owner_settings_enable_crossing_and_turn_off_with_signed_core(tmp_path):
    owner = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    owner.extra.update(timezone=UTC, notify=None)
    owner.clock.now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    core = owner.build()
    _enrol(owner, core)
    web = LocalSite(owner.docs)
    web.site.core_link = SignedLocalLink(owner, core)
    try:
        assert json.loads(web.call("GET", "/places/status")[1]) == {"wants_location": False}
        assert b"watchPosition" not in web.call("GET", "/settings")[1]
        assert web.call("POST", "/places/fix", AWAY)[0] == 409
        assert web.call("POST", "/places", ADD)[0] == 303
        assert b"watchPosition" not in web.call("GET", "/settings")[1]
        assert web.call("POST", "/places", ENABLE)[0] == 303
        page = web.call("GET", "/settings")[1]
        assert b"battery" in page and b"watchPosition" in page and b"place-source-state" in page
        assert json.loads(web.call("GET", "/places/status")[1]) == {"wants_location": True}
        for fix in (AWAY, HOME, HOME):
            assert web.call("POST", "/places/fix", fix)[0] == 204
        notices = [n for n in core.notifications.listing()["notifications"] if n["kind"] == "place_reminder"]
        assert len(notices) == 1 and notices[0]["record_id"] == "place1" and notices[0]["suggested_action"] is None
        stored = (tmp_path / "core" / "notifications.json").read_bytes()  # sealed (PRIV-P3): the coordinates are not in the file either
        assert b"1.2345" not in stored and b"2.3456" not in stored and b"2.1234" not in stored
        assert web.call("POST", "/places", {"action": "turn_off"})[0] == 303
        assert json.loads(web.call("GET", "/places/status")[1]) == {"wants_location": False}
        assert b"watchPosition" not in web.call("GET", "/settings")[1]
        assert web.call("POST", "/places/fix", AWAY)[0] == 409
        assert not [n for n in core.notifications.listing()["notifications"] if n["kind"] == "place_reminder"]
    finally:
        web.close()
        owner.close()


def test_held_crossing_is_not_released_after_disable_reenable_or_restart(tmp_path):
    owner = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    owner.extra.update(timezone=UTC, notify=None)
    owner.clock.now = datetime(2026, 12, 25, 23, tzinfo=UTC)
    try:
        core = owner.build()
        _enrol(owner, core)
        call = _api(owner, core)
        call("POST", ROUTE + "/settings", ADD)
        call("POST", ROUTE + "/settings", ENABLE)
        call("POST", ROUTE + "/fix", AWAY)
        call("POST", ROUTE + "/fix", HOME)
        assert [n.record_id for n in core.notifications.held] == ["place1"]
        call("POST", ROUTE + "/settings", {"action": "disable", "id": "place1"})
        call("POST", ROUTE + "/settings", ENABLE)
        owner.clock.now = datetime(2026, 12, 26, 8, tzinfo=UTC)
        assert core.notifications.release_held() == 0 and not core.notifications.held
        assert not core.notifications.listing()["notifications"]

        owner.clock.now = datetime(2026, 12, 26, 23, tzinfo=UTC)
        call("POST", ROUTE + "/fix", AWAY)
        call("POST", ROUTE + "/fix", HOME)
        assert [n.record_id for n in core.notifications.held] == ["place1"]
        core.close()
        restarted = owner.build()
        owner.clock.now = datetime(2026, 12, 27, 8, tzinfo=UTC)
        assert not _api(owner, restarted)("GET", ROUTE)["wants_location"]
        assert restarted.notifications.release_held() == 0 and not restarted.notifications.held
        assert not restarted.notifications.listing()["notifications"]
    finally:
        owner.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="optional browser-script test requires Node")
def test_browser_source_stops_on_hidden_page_owner_off_and_permission_revoke():
    script = atlas_setup_web.PLACE_SCRIPT.split("<script>", 1)[1].split("</script>", 1)[0]
    harness = """
const assert = require('node:assert/strict');
let active = true, watchCount = 0, cleared = 0, forwarded = 0, callback;
const state = {}, events = {}, permission = {state: 'granted'};
Object.defineProperty(globalThis, 'navigator', {value: {
  permissions: {query: async () => permission},
  geolocation: {
    watchPosition(fn) {callback = fn; watchCount++; return 17;},
    clearWatch(id) {assert.equal(id, 17); cleared++;}
  }
}});
globalThis.document = {hidden: false, getElementById: () => state,
  addEventListener(name, fn) {events[name] = fn;}};
globalThis.window = {addEventListener(name, fn) {events[name] = fn;}};
globalThis.BroadcastChannel = undefined;
let tick;
globalThis.setInterval = fn => {tick = fn;};
globalThis.fetch = async (path, options) => {
  if (path === '/places/status') return {ok: true, json: async () => ({wants_location: active})};
  if (path === '/places/fix') {forwarded++; return {ok: true};}
  if (path === '/places') {active = false; return {ok: true};}
  throw Error(path);
};
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    SCRIPT
    await flush();
    assert.equal(watchCount, 1);
    document.hidden = true;
    events.visibilitychange();
    assert.equal(cleared, 1);
    await callback({coords: {latitude: 1, longitude: 2, accuracy: 10}});
    assert.equal(forwarded, 0);
    document.hidden = false;
    events.visibilitychange();
    await flush();
    assert.equal(watchCount, 2);
    // Browser permission revoked: the source stops and the current Core reminders are turned off.
    permission.state = 'denied';
    permission.onchange();
    await flush();
    assert.equal(cleared, 2);
    assert.equal(active, false);
    await tick();
    assert.equal(watchCount, 2);
    await callback({coords: {latitude: 1, longitude: 2, accuracy: 10}});
    assert.equal(forwarded, 0);
    assert.match(state.textContent, /permission is off/);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    subprocess.run(["node", "-e", harness.replace("SCRIPT", script)], check=True, timeout=10)
