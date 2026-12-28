"""CON-02, UC-011, UC-027, UC-043 and UC-L19 as the owner meets them: the served website over a real Core. A connector is connected, checked and
disconnected through the signed owner routes; the pages then show what stopped. Synthetic bridges, loopback only."""

from __future__ import annotations

import base64
import hashlib
import http.client
import http.server
import json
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
from atlas_connections_web import _when
from atlas_mail_gmail_web import OWNER as GMAIL_OWNER
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_home_devices import REFERENCE, HouseBridge
from test_operations_api import OpsWorld

from atlas_core import contracts
from atlas_core.connectors import MemorySecrets
from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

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
        conn.request("GET" if form is None else "POST", path, form if form is None or isinstance(form, str) else urlencode(form), headers)
        response = conn.getresponse()
        body = response.read().decode()
        location = response.getheader("Location")
        conn.close()
        if response.status == 303:
            return self.page(location)
        assert response.status == 200, (path, response.status)
        return body

    def card(self, ident):
        """One card of the Connections page, or an empty string."""
        found = re.search(rf"<section class='card' id='{ident}'>.*?</section>", self.page("/connections"), re.S)
        return found.group(0) if found else ""

    def arm_schedule(self):
        """Arm 21.5 C for Thursday 19:31 (one minute after the reference time) from the Energy page."""
        form = hidden(self.page("/house?view=records"), "/house/arm") | {"weekday": "4", "time": "19:31", "zone": "Europe/Amsterdam", "target": "21.5"}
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
    assert "Testville" in web.page("/today?view=records") and "Whole home: 710 Wh measured" in web.page("/house?view=records")

    web.connector("weather", "disconnect")
    web.connector("home", "disconnect")

    home = web.page("/today?view=records")
    assert "Testville" not in home and "Weather (optional, connected service): unavailable" in home
    energy = web.page("/house?view=records")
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
    waiting = web.page("/actions") + web.page("/actions?view=decisions")
    approve = hidden(waiting, "/actions/approve")
    assert "messaging.send_message: <strong>Waiting for you</strong>" in waiting

    web.connector("messaging", "disconnect")
    web.connector("home", "disconnect")

    after = web.page("/actions") + web.page("/actions?view=decisions")
    assert "Waiting for you</h2>" not in after and "action='/actions/approve'" not in after
    assert "messaging.send_message: <strong>Cannot be approved here: its connection was disconnected or changed" in after
    assert "Nothing was decided or run" in web.page("/actions/approve", approve)
    assert HELD in web.page("/house?view=records")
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
    card = web.card("home")
    assert "<h3>Home and devices</h3>" in card and "The account changed:" in card and "synthetic-account" not in web.page("/connections")
    assert "No home bridge is connected." in web.page("/house?view=records")
    assert "Not changed: connector revoked." in web.page("/house/set", held)
    web.slot_arrives()
    assert web.home.applied == 0
    web.connector("home", "connect")  # the owner's explicit second connect
    assert "The account changed:" not in web.page("/connections")
    assert HELD in web.page("/house?view=records")  # the old account's schedule does not pass to the new one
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
    assert "No app is connected." in web.page("/connections")
    web.connector("home", "connect")
    web.connector("weather", "connect")
    held = web.previewed()
    shown, card = web.page("/connections"), web.card("home")
    assert "<h3>Home and devices</h3><p class='state ok'><strong>Connected</strong>" in card
    assert "<h4>Can read</h4><ul><li>Device state</li><li>Energy</li><li>Environment</li></ul>" in card
    assert "Set a thermostat target temperature: does not ask; it can be undone" in card
    assert "Unlock a door or disable an alarm: asks you each time" in card
    assert "Last successful check: 1" in card and "none since" not in card
    assert hidden(card, "/connections/disconnect") == {"connector": "home"}
    assert "synthetic-account" not in shown and CREDENTIALS["address"] not in shown

    done = web.page("/connections/disconnect", {"connector": "home"})

    assert "<h2>Receipt</h2><p>Home and devices: disconnected." in done
    assert "<strong>Not connected</strong>" in web.card("home") and "/connections/disconnect" not in web.card("home")
    assert "<strong>Connected</strong>" in web.card("weather")
    assert "<li>home: <strong>Not connected</strong></li>" in web.page("/capabilities")
    assert "Not changed: connector revoked." in web.page("/house/set", held)
    assert "did not confirm" in web.page("/connections/disconnect", {"connector": "../devices"})


def test_con01_the_card_names_the_service_and_a_fingerprint_of_the_account_never_its_name(web):
    """CON-01 / UC-027: the card shows which service and which provider account the link is for. The account is shown only as a short fingerprint
    (the same digest the Core compares for UC-043), and the full address and the account name never appear on the page."""
    web.connector("home", "connect")
    fingerprint = hashlib.sha256(web.home.account_name.encode("utf-8")).hexdigest()[:12]
    card = web.card("home")
    assert "Service: example.invalid." in card
    assert f"Account: fingerprint {fingerprint} (the name is not shown)." in card
    assert web.home.account_name not in web.page("/connections")
    assert CREDENTIALS["address"] not in web.page("/connections")

    web.home.account_name = None  # the service names no account on the next link
    web.connector("home", "connect")

    assert "Account: not named by the service." in web.card("home")


def test_con01_the_owner_connects_from_the_card_with_only_the_ticked_scopes(web):
    form = web.card("home")
    assert "Set a thermostat target temperature" in form and " checked" not in form  # nothing is ticked for the owner
    fields = {"connector": "home", **CREDENTIALS}
    assert "tick at least one thing" in web.page("/connections/connect", fields)
    assert "<strong>Not connected</strong>" in web.card("home")
    assert "did not accept" in web.page("/connections/connect", fields | {"read": "messages"})  # not a scope of this service
    assert "<strong>Not connected</strong>" in web.card("home")

    done = web.page("/connections/connect", fields | {"read": "device_state"})

    assert "Home and devices: connected." in done and "Allowed to read: device state. Allowed to change: nothing." in done
    assert "synthetic" not in done.split("id='home'")[0] and CREDENTIALS["address"] not in done
    card = web.card("home")
    assert "Energy (you did not allow this)" in card and "Set a thermostat target temperature (you did not allow this)" in card
    assert "710 Wh" not in web.page("/house?view=records")  # the energy report was not allowed, so it is not read
    held = web.previewed()
    assert "Not changed" in web.page("/house/set", held) and web.home.applied == 0  # nor may the thermostat be changed
    asked = web.client.act("home.unlock_door", {"id": "front"})
    assert asked["status"] == "refused" and asked["code"] == "scope_not_permitted"  # refused before any approval is asked for

    _restart(web)  # the choice survives a restart
    web.connector("home", "check")
    assert "Energy (you did not allow this)" in web.card("home")
    assert web.client.act("home.unlock_door", {"id": "front"})["code"] == "scope_not_permitted"

    both = urlencode([*fields.items(), ("read", "device_state"), ("read", "energy"), ("write", "set_heating_target")])
    assert "Allowed to change: Set a thermostat target temperature." in web.page("/connections/connect", both)  # the owner's relink widens it
    assert "Target set to 21.0 C." in web.page("/house/set", web.previewed()) and web.home.applied == 1


def test_uc027_a_failed_check_and_a_refused_relink_are_said_as_they_are(web):
    web.connector("home", "connect")
    web.home.verdict = "unreachable"
    checked = web.page("/connections/check", {"connector": "home"})
    assert "the check failed. The service did not answer." in checked and "<strong>Needs attention</strong>" in web.card("home")
    web.home.verdict = "ok"
    assert "Home and devices: the service answered at" in web.page("/connections/check", {"connector": "home"})
    web.home.verdict = "unauthorised"
    refused = web.page("/connections/connect", {"connector": "home", **CREDENTIALS, "read": "energy"})
    assert "Home and devices: not connected, and any earlier sign-in for it was removed." in refused
    assert "<strong>Not connected</strong>" in web.card("home")
    assert "The Core did not run that check." in web.page("/connections/check", {"connector": "home"})


def test_uc027_the_last_successful_check_is_shown_after_a_restart_and_the_signed_list_follows_the_contract(web):
    """UC-027 / CON-01: the card keeps the moment the service last answered across a restart, and the signed connector list the page reads
    validates against the 1.1 contract."""
    web.connector("home", "connect")
    assert "Last successful check: none" not in web.card("home")
    web.home.verdict = "unreachable"  # the service does not answer when the Core starts again
    _restart(web)
    card = web.card("home")
    assert "<strong>Needs attention</strong>" in card and "Last successful check: " in card
    assert "Last successful check: none" not in card
    listed = web.client.get("/v1/connectors")
    contracts.validate("ConnectorList", listed, "1.1")
    home = next(row for row in listed["connectors"] if row["id"] == "home")
    assert home["last_ok_at"] is not None and home["state"] == "needs_attention"


def test_uc027_the_owner_pairs_a_device_sees_it_and_revokes_it_from_the_page(web):
    assert "No device is paired." in web.page("/connections")
    opened = web.page("/connections/pair", {})
    code = re.search(r"Code: <code>([^<]+)</code>", opened).group(1)
    assert "No device is paired." in opened and code not in web.page("/connections")  # shown once
    key = Ed25519PrivateKey.generate()
    phone = atlas_client.AtlasClient(str(web.world.sock), key, "new-phone-0001", clock=web.world.clock)
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    phone.pair_device(code, "new-phone-0001", "<Synthetic> phone", public, "nonce-abcdefgh")
    assert "Last successful request: none recorded yet" in web.card("new-phone-0001")
    assert phone.get("/v1/index/status") is not None

    card = web.card("new-phone-0001")
    assert "<h3>&lt;Synthetic&gt; phone (new-phone-0001)</h3>" in card and "<strong>Active</strong>" in card
    assert "Last successful request: 1" in card
    assert hidden(card, "/connections/revoke-device") == {"device": "new-phone-0001"}

    done = web.page("/connections/revoke-device", {"device": "new-phone-0001"})

    assert "<h2>Receipt</h2><p>Device new-phone-0001: revoked. It can no longer use Atlas, and its last successful request is cleared." in done
    card = web.card("new-phone-0001")
    assert "<strong>Revoked</strong>" in card and "Revoked: 1" in card and "action=" not in card
    assert "no last successful request is kept for it" in card and "Last successful request" not in card
    listed = web.client.get("/v1/devices")
    contracts.validate("DeviceList", listed, "1.1")
    assert next(row for row in listed["devices"] if row["device_id"] == "new-phone-0001")["last_ok_at"] is None
    _restart(web)
    assert "Last successful request" not in web.card("new-phone-0001") and "<strong>Revoked</strong>" in web.card("new-phone-0001")
    with pytest.raises(atlas_client.ClientError):
        phone.get("/v1/index/status")
    assert "did not revoke that device" in web.page("/connections/revoke-device", {"device": "unknown-device-1"})
    assert "did not revoke that device" in web.page("/connections/revoke-device", {"device": "client-mac-0001"})  # the last owner stays


def _restart(web):
    """The Core stops and starts again on the same data folder and secrets; the website is pointed at the new Core."""
    web.core.close()
    web.core = web.world.build()
    web.core.start()
    web.client = web.world.client()
    link = atlas_core_link.CoreLink(web.client)
    web.site.core_link, web.site.core_fetch, web.site.core_post = link, link.fetch, link.post


def test_uc032_signed_capability_screen_across_restart(web):
    web.connector("home", "connect")
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Connected</strong></li>" in shown and "<strong>Connected</strong>" in web.card("home")
    assert "The account changed:" not in web.card("home")
    web.home.account_name = "synthetic-account-b"
    refused = web.connector("home", "connect")
    assert refused["state"] == "not_connected" and refused["problem"] == "identity_changed"
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Not connected</strong></li>" in shown and "The account changed:" in web.card("home")
    assert "<strong>Connected</strong>" not in web.card("home") and "synthetic-account" not in web.page("/connections")
    _restart(web)
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Not connected</strong></li>" in shown and "The account changed:" in web.card("home")  # still said after a restart
    web.connector("home", "connect")  # the owner's explicit connect to the new account
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Connected</strong></li>" in shown and "The account changed:" not in web.card("home")
    _restart(web)
    shown = web.page("/capabilities")
    assert "<li>home: <strong>Connected</strong></li>" in shown and "The account changed:" not in web.card("home")


def test_uc027_an_active_device_shows_its_last_successful_request_after_a_restart(web):
    """UC-027 (a): the paired device's last accepted request is on its Connections card after the Core restarts, read through the page."""
    opened = web.page("/connections/pair", {})
    code = re.search(r"Code: <code>([^<]+)</code>", opened).group(1)
    key = Ed25519PrivateKey.generate()
    phone = atlas_client.AtlasClient(str(web.world.sock), key, "new-phone-0002", clock=web.world.clock)
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    phone.pair_device(code, "new-phone-0002", "Synthetic phone", public, "nonce-ijklmnop")
    assert phone.get("/v1/index/status") is not None
    before = web.card("new-phone-0002")
    assert "Last successful request: none recorded yet" not in before and "Last successful request: " in before

    _restart(web)

    after = web.card("new-phone-0002")
    assert "<strong>Active</strong>" in after and "Last successful request: " in after
    assert "Last successful request: none recorded yet" not in after
    assert "until you revoke the device" in after


def test_uc027_gmail_shows_its_last_check_as_history_after_a_restart_while_not_connected(web, tmp_path):
    """UC-027 (e): the Gmail card shows the last successful check, labelled as history from before the restart while the card says not connected."""

    class Profile:
        def __call__(self, method, path, headers, body, *, require_public, before_send):
            return 200, json.dumps({"emailAddress": "owner@example.test"}).encode()

    history = tmp_path / "mail-checks.json"
    when = REFERENCE - timedelta(days=1)

    def sessions():
        return ProviderMailSession(ProviderMailSearch(transport=Profile()), history=history, wall=lambda: when)

    first = sessions()
    web.site.mail_connect = ProviderMailConnect(first)
    first.install(
        GMAIL_OWNER, MailCredentials("gmail", "https://www.googleapis.com/auth/gmail.readonly", 10**12, "fixtureToken", None), owner_current=lambda: True
    )
    assert "<strong>Connected</strong>" in web.card("gmail") and "Last successful check: " in web.card("gmail")

    web.site.mail_connect = ProviderMailConnect(sessions())  # the website starts again; no link is restored
    card = web.card("gmail")
    assert "<strong>Not connected</strong>" in card and "<strong>Connected</strong>" not in card
    assert "before restart; not connected since restart" in card
    assert "Last successful check: none recorded for Gmail" not in card
    assert "Disconnect Gmail" not in card and "owner@example.test" not in card


def test_uc027_gmail_with_no_recorded_check_says_so_and_shows_no_time(web, tmp_path):
    web.site.mail_connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch(), history=tmp_path / "none.json"))
    card = web.card("gmail")
    assert "<strong>Not connected</strong>" in card and "Last successful check: none recorded for Gmail." in card
    assert "before restart" not in card and "Not connected now" not in card


def test_uc027_gmail_names_the_address_google_gave_or_says_it_did_not(web, tmp_path):
    """UC-027 (d): the Gmail card shows the address Google named at sign-in, or says that Google named none."""

    answers = {"body": json.dumps({"emailAddress": "owner@example.test"}).encode()}

    class Profile:
        def __call__(self, method, path, headers, body, *, require_public, before_send):
            return 200, answers["body"]

    scope = "https://www.googleapis.com/auth/gmail.readonly"
    for body, shown in (
        (json.dumps({"emailAddress": "owner@example.test"}).encode(), "<strong>owner@example.test</strong>"),
        (b"not json", "not named by Google for this sign-in"),
    ):
        answers["body"] = body
        sessions = ProviderMailSession(ProviderMailSearch(transport=Profile()), history=tmp_path / f"{len(shown)}.json")
        web.site.mail_connect = ProviderMailConnect(sessions)
        sessions.install(GMAIL_OWNER, MailCredentials("gmail", scope, 10**12, "fixtureToken", None), owner_current=lambda: True)
        sessions.learn_account(GMAIL_OWNER, "gmail", owner_current=lambda: True)
        assert shown in web.card("gmail")
        sessions.close()


def _gmail_credentials():
    return MailCredentials("gmail", "https://www.googleapis.com/auth/gmail.readonly", 10**12, "fixtureToken", None)


def _profile(answers):
    class Profile:
        def __call__(self, method, path, headers, body, *, require_public, before_send):
            return 200, json.dumps({"emailAddress": answers["email"]}).encode()

    return Profile()


def test_uc027_a_changed_gmail_account_shows_only_the_new_account_and_its_own_check_time(web, tmp_path):
    """UC-027: a reconnect with a different Google account replaces the old account and its check time on the card; nothing of the old one stays."""
    answers, now = {"email": "old-account@example.test"}, [REFERENCE]
    session = ProviderMailSession(ProviderMailSearch(transport=_profile(answers)), history=tmp_path / "checks.json", wall=lambda: now[0])
    web.site.mail_connect = ProviderMailConnect(session)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
    session.learn_account(GMAIL_OWNER, "gmail", owner_current=lambda: True)
    assert "old-account@example.test" in web.card("gmail") and _when(REFERENCE) in web.card("gmail")

    now[0], answers["email"] = REFERENCE + timedelta(hours=3), "new-account@example.test"
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)  # the owner's reconnect, before Google names the account
    between = web.card("gmail")
    assert "old-account" not in between and "new-account" not in between
    assert "not named by Google for this sign-in" in between and f"Last successful check: {_when(now[0])}." in between
    assert _when(REFERENCE) not in between

    session.learn_account(GMAIL_OWNER, "gmail", owner_current=lambda: True)
    card = web.card("gmail")
    assert (
        "<strong>new-account@example.test</strong>" in card
        and f"Last successful check: {_when(now[0])}, made for <strong>new-account@example.test</strong>." in card
    )
    assert "old-account" not in card and _when(REFERENCE) not in card


def test_uc027_revoking_the_website_sign_in_leaves_the_core_sign_in_shown_as_the_cores(web, tmp_path, monkeypatch):
    """UC-027: when the Core keeps its own sign-in, the card shows the website as not connected and the Core as connected, with no website account or
    check time, and the receipt says the Core's sign-in could not be dropped."""
    answers = {"email": "owner@example.test"}
    session = ProviderMailSession(ProviderMailSearch(transport=_profile(answers)), history=tmp_path / "checks.json", wall=lambda: REFERENCE)
    web.site.mail_connect = ProviderMailConnect(session)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
    session.learn_account(GMAIL_OWNER, "gmail", owner_current=lambda: True)
    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_state", lambda link: "connected")
    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_sign_out", lambda link: False)  # the Core still says it is signed in
    assert "<strong>Connected</strong>" in web.card("gmail")

    done = web.page("/connections/gmail-disconnect", {})

    assert "could not be dropped" in done
    card = web.card("gmail")
    assert "<strong>Core sign-in only</strong>" in card and "Core sign-in for answers: connected" in card
    assert "Website sign-in: not connected." in card
    assert "owner@example.test" not in card and _when(REFERENCE) not in card and "Last successful check" not in card


def test_uc027_the_core_gmail_sign_in_can_be_revoked_from_its_own_control_and_the_website_sign_in_stays(web, tmp_path, monkeypatch):
    """UC-027: the owner revokes the Core's Gmail sign-in alone from its own control; the website sign-in and its account stay, and the card
    shows the Core as not connected."""
    answers = {"email": "owner@example.test"}
    session = ProviderMailSession(ProviderMailSearch(transport=_profile(answers)), history=tmp_path / "checks.json", wall=lambda: REFERENCE)
    web.site.mail_connect = ProviderMailConnect(session)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
    session.learn_account(GMAIL_OWNER, "gmail", owner_current=lambda: True)
    core = {"state": "connected", "calls": 0}

    def sign_out(link):
        core["calls"] += 1
        core["state"] = "not_connected"
        return True

    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_state", lambda link: core["state"])
    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_sign_out", sign_out)
    before = web.card("gmail")
    assert "action='/connections/gmail-core-disconnect'" in before and "action='/connections/gmail-disconnect'" in before

    done = web.page("/connections/gmail-core-disconnect", {})

    assert core["calls"] == 1
    assert "Gmail sign-in for answers is dropped. The website sign-in is unchanged." in done
    card = web.card("gmail")
    assert "Core sign-in for answers: not connected" in card and "Core sign-in only" not in card
    assert "<strong>Connected</strong>" in card and "<strong>owner@example.test</strong>" in card
    assert "Website sign-in: connected" in card
    assert "action='/connections/gmail-core-disconnect'" not in card


def test_uc027_revoking_both_gmail_sign_ins_leaves_no_check_time_or_account_on_the_card(web, tmp_path, monkeypatch):
    """UC-027: the owner disconnects Gmail while the Core also holds it; both sign-ins end, and the card shows neither a check time nor an account."""
    answers = {"email": "owner@example.test"}
    session = ProviderMailSession(ProviderMailSearch(transport=_profile(answers)), history=tmp_path / "checks.json", wall=lambda: REFERENCE)
    web.site.mail_connect = ProviderMailConnect(session)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
    session.learn_account(GMAIL_OWNER, "gmail", owner_current=lambda: True)
    core = {"state": "connected"}

    def sign_out(link):
        core["state"] = "not_configured"
        return True

    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_state", lambda link: core["state"])
    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_sign_out", sign_out)

    done = web.page("/connections/gmail-disconnect", {})

    assert "could not be dropped" not in done
    card = web.card("gmail")
    assert "<strong>Not connected</strong>" in card and "Last successful check: none recorded for Gmail." in card
    assert _when(REFERENCE) not in card and "owner@example.test" not in card and "Account:" not in card
    assert "Clear last check history" not in card


def test_uc027_a_search_that_ends_after_a_reconnect_does_not_give_the_new_account_the_old_check_time(web, tmp_path):
    """UC-027: a search that was already running when the owner reconnected records no check for the new account; the new account keeps its own time."""
    from test_gmail_last_check_history import Mailbox

    old_stamp, new_stamp = REFERENCE + timedelta(hours=1), REFERENCE + timedelta(hours=2)
    state, box = {"now": REFERENCE, "armed": False}, {}

    def wall():
        if state["armed"]:  # the search's own time is taken after the reconnect has happened
            state["armed"] = False
            box["session"].disconnect(GMAIL_OWNER, "gmail")
            state["now"] = new_stamp
            box["session"].install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
            return old_stamp
        return state["now"]

    session = ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=tmp_path / "checks.json", wall=wall)
    box["session"] = session
    web.site.mail_connect = ProviderMailConnect(session)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
    state["armed"] = True

    with pytest.raises(OSError):
        session.search(GMAIL_OWNER, "gmail", "papers", owner_current=lambda: True)

    assert session.last_check(GMAIL_OWNER, "gmail") == (new_stamp, False)
    card = web.card("gmail")
    assert f"Last successful check: {_when(new_stamp)}." in card and _when(old_stamp) not in card


def test_uc027_a_selected_gmail_read_on_the_page_moves_the_card_last_check(web, tmp_path):
    """UC-027 (e): reading one selected message through the website is a successful check, so the card shows that time, not the sign-in time."""
    from test_gmail_last_check_history import Mailbox

    clock = [REFERENCE]
    session = ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=tmp_path / "checks.json", wall=lambda: clock[0])
    web.site.mail_connect = ProviderMailConnect(session)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)
    clock[0] = REFERENCE + timedelta(hours=1)
    ticket, count, _ = session.search(GMAIL_OWNER, "gmail", "papers", owner_current=lambda: True)
    assert count == 1
    read_at = REFERENCE + timedelta(hours=2)
    clock[0] = read_at
    assert "Papers" in web.page(f"/mail/gmail/read?ticket={ticket}&n=1")

    card = web.card("gmail")
    assert f"Last successful check: {_when(read_at)}." in card and f"Last successful check: {_when(REFERENCE)}" not in card


def test_uc027_clear_history_on_the_page_removes_the_stored_gmail_check_while_disconnected(web, tmp_path):
    history = tmp_path / "checks.json"
    ProviderMailSession(ProviderMailSearch(), history=history, wall=lambda: REFERENCE - timedelta(days=1)).install(
        GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True
    )
    web.site.mail_connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch(), history=history))
    before = web.card("gmail")
    assert "before restart; not connected since restart" in before and "Clear last check history" in before

    web.page("/connections/gmail-forget", {})

    after = web.card("gmail")
    assert "before restart" not in after and "Last successful check: none recorded for Gmail." in after
    assert "Clear last check history" not in after
    assert ProviderMailSession(ProviderMailSearch(), history=history).last_check(GMAIL_OWNER, "gmail") == (None, False)


def test_uc027_a_core_only_gmail_sign_in_on_the_page_takes_no_website_label_check_or_account(web, tmp_path, monkeypatch):
    monkeypatch.setattr(atlas_web.mail_gmail_web, "core_state", lambda link: "connected")
    web.site.mail_connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch(), history=tmp_path / "none.json"))

    card = web.card("gmail")

    assert "<strong>Core sign-in only</strong>" in card and "<strong>Connected</strong>" not in card
    assert "Website sign-in: not connected." in card and "Core sign-in for answers: connected" in card
    assert "Last successful check" not in card and "Account:" not in card


class _DurableHistory:
    """UC-027 test store: a file-like history whose writes can be made to fail."""

    def __init__(self, rows):
        self.rows, self.fail = dict(rows), False

    def load(self):
        return dict(self.rows)

    def save(self, rows):
        if self.fail:
            raise OSError("disk full")
        self.rows = dict(rows)


def test_uc027_a_disconnect_whose_history_write_fails_keeps_the_owners_time_until_a_clear_is_durable():
    from test_gmail_last_check_history import Mailbox

    """UC-027: when the durable write fails on disconnect, the owner's stored time is kept, so after a restart it is still shown and a clear can be retried and made durable."""
    store = _DurableHistory({"gmail": {"owner": GMAIL_OWNER, "at": REFERENCE.isoformat()}})
    session = ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=store, wall=lambda: REFERENCE)
    session.install(GMAIL_OWNER, _gmail_credentials(), owner_current=lambda: True)

    store.fail = True
    assert session.disconnect(GMAIL_OWNER, "gmail") is False
    assert session.last_check(GMAIL_OWNER, "gmail") == (REFERENCE, False)  # still shown, not silently dropped

    store.fail = False
    restarted = ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=store, wall=lambda: REFERENCE)
    assert restarted.last_check(GMAIL_OWNER, "gmail") == (REFERENCE, True)  # still durable after a restart, shown as not refreshed this run

    assert restarted.forget_history(GMAIL_OWNER, "gmail") is True
    assert store.rows == {}
    assert ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=store, wall=lambda: REFERENCE).last_check(GMAIL_OWNER, "gmail") == (None, False)
