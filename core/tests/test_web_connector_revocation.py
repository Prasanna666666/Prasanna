"""CON-02, UC-011, UC-027, UC-043 and UC-L19 as the owner meets them: the served website over a real Core. A connector is connected, checked and
disconnected through the signed owner routes; the pages then show what stopped. Synthetic bridges, loopback only."""

from __future__ import annotations

import base64
import http.client
import http.server
import re
import sys
import threading
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_client
import atlas_core_link
import atlas_web
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_home_devices import REFERENCE, HouseBridge
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets

CREDENTIALS = {"address": "https://example.invalid", "token": "synthetic"}


class Home(HouseBridge):
    account_name = "synthetic-account-a"
    verdict = "ok"

    def check(self, credentials):
        return self.verdict

    def account(self, credentials):
        return self.account_name


class Weather:
    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        return {"area": "Testville", "temperature_tenths_c": 100, "condition": "rain", "observed_at": REFERENCE.isoformat()}


class Messaging:
    def __init__(self):
        self.sent = []

    def check(self, credentials):
        return "ok"

    def act(self, action, payload, credentials):
        self.sent.append(payload)
        return {"done": True}


class Website:
    def __init__(self, tmp_path):
        self.home, self.messaging = Home(), Messaging()
        adapters = {"home": self.home, "weather": Weather(), "messaging": self.messaging}
        self.world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters=adapters)
        self.world.clock.now = REFERENCE
        self.home.clock = self.world.clock
        self.core = self.world.build()
        self.core.start()
        self.client = self.world.client()
        link = atlas_core_link.CoreLink(self.client)
        docs = tmp_path / "site-docs"
        docs.mkdir()
        self.site = atlas_web.Site(docs, save_topics=False)
        self.site.core_link, self.site.core_fetch, self.site.core_post = link, link.fetch, link.post
        atlas_web.Handler.site = self.site
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.world.close()

    def connector(self, name, move):
        body = {"fields": CREDENTIALS} if move == "connect" else {}
        return self.client.post_json(f"/v1/connectors/{name}/{move}", body)

    def page(self, path, form=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=30)
        headers = {"Host": "127.0.0.1", "Cookie": f"{atlas_web.COOKIE}={self.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        conn.request("GET" if form is None else "POST", path, None if form is None else urlencode(form), headers)
        response = conn.getresponse()
        body = response.read().decode()
        location = response.getheader("Location")
        conn.close()
        if response.status == 303:
            return self.page(location)
        assert response.status == 200, (path, response.status)
        return body

    def arm_schedule(self):
        """Arm 21.5 C for Thursday 19:31 (one minute after the reference time) from the Energy page."""
        form = hidden(self.page("/house"), "/house/arm") | {"weekday": "4", "time": "19:31", "zone": "Europe/Amsterdam", "target": "21.5"}
        assert "Heating schedule running." in self.page("/house/arm", form)

    def slot_arrives(self):
        self.world.clock.now = REFERENCE + timedelta(minutes=1)
        self.core.heating_schedule.tick()

    def previewed(self):
        return hidden(self.page("/house/preview", {"device": "living", "target": "21.0"}), "/house/set")


def hidden(page, action):
    form = page.split(f"action='{action}'>", 1)[1].split("</form>", 1)[0]
    return dict(re.findall(r"<input type='hidden' name='([a-z_0-9]+)' value='([^']*)'>", form))


HELD = "The heating schedule is held: the home connection changed since it was armed."


@pytest.fixture
def web(tmp_path):
    site = Website(tmp_path)
    yield site
    site.close()


def test_con02_a_revoked_connector_refuses_every_action_until_it_authenticates_again(web):
    web.connector("home", "connect")
    done = web.page("/house/set", web.previewed())
    receipt = hidden(done, "/house/undo")
    held = hidden(web.page("/house/preview", {"device": "living", "target": "22.0"}), "/house/set")
    assert web.home.applied == 1

    web.connector("home", "disconnect")

    assert "Not changed: connector revoked." in web.page("/house/set", held)
    assert "Not undone." in web.page("/house/undo", receipt)
    assert "Cannot be undone now" in web.page("/actions")
    assert web.home.applied == 1 and web.home.target == 210
    web.connector("home", "connect")
    assert "Target set to 22.0 C." in web.page("/house/set", hidden(web.page("/house/preview", {"device": "living", "target": "22.0"}), "/house/set"))
    assert web.home.applied == 2


def test_uc011_a_revoked_source_leaves_the_briefing_the_energy_page_and_the_watchers_with_the_limit_said(web):
    web.connector("home", "connect")
    web.connector("weather", "connect")
    web.page("/watchers/settings", {"watcher_id": "connector_weather", "paused": "no"})
    web.page("/briefing/schedule", {"cadence": "daily", "time": "19:31", "area_connected_weather": "1"})
    web.world.clock.now = REFERENCE + timedelta(hours=1, minutes=1)  # 19:31 in the briefing's zone, UTC here
    web.core.briefing.tick()
    assert "Testville" in web.page("/today") and "Whole home: 710 Wh measured" in web.page("/house")

    web.connector("weather", "disconnect")
    web.connector("home", "disconnect")

    home = web.page("/today")
    assert "Testville" not in home and "Weather (optional, connected service): unavailable" in home
    energy = web.page("/house")
    assert "No home bridge is connected." in energy and "710 Wh" not in energy
    assert "Connected service: weather</h2><p>State: stopped, disconnected." in web.page("/watchers")


def test_ucl19_revocation_stops_the_waiting_approval_and_the_armed_schedule_and_says_why(web):
    web.connector("home", "connect")
    web.connector("messaging", "connect")
    web.arm_schedule()
    web.client.post_json(
        "/v1/actions",
        {"action": "messaging.send_message", "payload": {"to": "x", "text": "synthetic"}, "idempotency_key": "synthetic-send-0001"},
    )
    waiting = web.page("/actions")
    approve = hidden(waiting, "/actions/approve")
    assert "messaging.send_message: <strong>Waiting for you</strong>" in waiting

    web.connector("messaging", "disconnect")
    web.connector("home", "disconnect")

    after = web.page("/actions")
    assert "Nothing is waiting for your approval." in after and "action='/actions/approve'" not in after
    assert "messaging.send_message: <strong>Cannot be approved here: its connection was disconnected or changed" in after
    assert "Nothing was decided or run" in web.page("/actions/approve", approve)
    assert HELD in web.page("/house")
    web.slot_arrives()
    assert web.messaging.sent == [] and web.home.applied == 0


def test_uc043_a_changed_account_is_not_bound_and_nothing_made_for_the_old_one_runs(web):
    web.connector("home", "connect")
    web.arm_schedule()
    held = web.previewed()
    web.home.account_name = "synthetic-account-b"

    refused = web.connector("home", "connect")

    assert refused["state"] == "not_connected" and refused["problem"] == "identity_changed"
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Not connected</strong></li>" in shown
    assert "<h3>Home and devices</h3>" in shown and "The account changed:" in shown and "synthetic-account" not in shown
    assert "No home bridge is connected." in web.page("/house")
    assert "Not changed: connector revoked." in web.page("/house/set", held)
    web.slot_arrives()
    assert web.home.applied == 0
    web.connector("home", "connect")  # the owner's explicit second connect
    assert "The account changed:" not in web.page("/capabilities")
    assert HELD in web.page("/house")  # the old account's schedule does not pass to the new one
    web.slot_arrives()
    assert web.home.applied == 0


def test_uc027_the_inventory_shows_a_permission_taken_back_and_the_revocation(web):
    web.connector("home", "connect")
    assert "<li>home: <strong>Connected</strong></li>" in web.page("/capabilities")
    held = web.previewed()
    web.home.verdict = "unauthorised"  # the provider takes the permission back; the owner's check detects it

    web.connector("home", "check")

    assert "<li>home: <strong>Needs attention</strong></li>" in web.page("/capabilities")
    assert "Not changed: connector revoked." in web.page("/house/set", held)
    web.connector("home", "disconnect")
    assert "<li>home: <strong>Not connected</strong></li>" in web.page("/capabilities")
    assert web.home.applied == 0


def test_uc027_the_owner_sees_each_connected_app_with_its_scopes_and_disconnects_it_from_the_page(web):
    assert "No app is connected." in web.page("/capabilities")
    web.connector("home", "connect")
    web.connector("weather", "connect")
    held = web.previewed()
    shown = web.page("/capabilities")
    assert "<h3>Home and devices</h3><p>State: <strong>Connected</strong>. Can read: device state, energy, environment." in shown
    assert "Set a thermostat target temperature: does not ask; it can be undone" in shown
    assert "Unlock a door or disable an alarm: asks you each time" in shown
    assert hidden(shown, "/capabilities/disconnect") == {"connector": "home"}
    assert "synthetic-account" not in shown and CREDENTIALS["address"] not in shown

    done = web.page("/capabilities/disconnect", {"connector": "home"})

    assert "<h2>Receipt</h2><p>Home and devices: disconnected." in done
    assert "<h3>Home and devices</h3>" not in done and "value='weather'" in done
    assert "<li>home: <strong>Not connected</strong></li>" in done
    assert "Not changed: connector revoked." in web.page("/house/set", held)
    assert "did not confirm" in web.page("/capabilities/disconnect", {"connector": "../devices"})


def test_uc027_the_owner_sees_enrolled_devices_and_revokes_one_from_the_page(web):
    offer = web.client.open_pairing_offer()
    key = Ed25519PrivateKey.generate()
    phone = atlas_client.AtlasClient(str(web.world.sock), key, "new-phone-0001", clock=web.world.clock)
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    phone.pair_device(offer["code"], "new-phone-0001", "<Synthetic> phone", public, "nonce-abcdefgh")
    assert phone.get("/v1/index/status") is not None

    shown = web.page("/capabilities")
    assert "<h3>&lt;Synthetic&gt; phone (new-phone-0001)</h3>" in shown and "<strong>Active</strong>" in shown
    assert hidden(shown, "/capabilities/revoke-device") == {"device": "new-phone-0001"}

    done = web.page("/capabilities/revoke-device", {"device": "new-phone-0001"})

    assert "<h2>Receipt</h2><p>Device new-phone-0001: revoked." in done
    assert "<strong>Revoked</strong>: 2" in done and "action='/capabilities/revoke-device'" not in done
    with pytest.raises(atlas_client.ClientError):
        phone.get("/v1/index/status")
    assert "did not revoke that device" in web.page("/capabilities/revoke-device", {"device": "unknown-device-1"})
    assert "did not revoke that device" in web.page("/capabilities/revoke-device", {"device": "client-mac-0001"})  # the last owner stays


def _restart(web):
    """The Core stops and starts again on the same data folder and secrets; the website is pointed at the new Core."""
    web.core.close()
    web.core = web.world.build()
    web.core.start()
    web.client = web.world.client()
    link = atlas_core_link.CoreLink(web.client)
    web.site.core_link, web.site.core_fetch, web.site.core_post = link, link.fetch, link.post


def test_uc032_the_capability_screen_shows_connected_then_changed_then_connected_again_across_a_restart(web):
    web.connector("home", "connect")
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Connected</strong></li>" in shown and "State: <strong>Connected</strong>" in shown
    assert "The account changed:" not in shown
    web.home.account_name = "synthetic-account-b"
    refused = web.connector("home", "connect")
    assert refused["state"] == "not_connected" and refused["problem"] == "identity_changed"
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Not connected</strong></li>" in shown and "The account changed:" in shown
    assert "State: <strong>Connected</strong>" not in shown and "synthetic-account" not in shown
    _restart(web)
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Not connected</strong></li>" in shown and "The account changed:" in shown  # still said after a restart
    web.connector("home", "connect")  # the owner's explicit connect to the new account
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Connected</strong></li>" in shown and "The account changed:" not in shown
    _restart(web)
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Connected</strong></li>" in shown and "The account changed:" not in shown
