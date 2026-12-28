"""The signed owner thermostat path uses exact bridge state; no real device involved.

HOM-01, UC-019, UC-052: the website's home energy panel is also driven here over a real Core and its signed routes."""

from __future__ import annotations

import http.client
import http.server
import re
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_home_web
import atlas_web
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


# ---- the website panel ---------------------------------------------------------------------------
REFERENCE = datetime(2026, 12, 17, 18, 30, 0, tzinfo=UTC)  # 19:30 Thursday CET
START, END = "2026-12-17T06:00:00+00:00", "2026-12-17T07:00:00+00:00"


def _interval(start, end, wh, quality="measured"):
    return {"starts_at": start, "ends_at": end, "energy_wh": wh, "quality": quality}


class HouseBridge(Bridge):
    """The thermostat bridge above with a synthetic meter report added."""

    def __init__(self):
        super().__init__()
        self.energy = {
            "starts_at": START,
            "ends_at": "2026-12-17T08:00:00+00:00",
            "intervals": [_interval(START, END, 710)],
            "devices": [
                {"id": "heater", "intervals": [_interval(START, END, 220)]},
                {"id": "fan", "intervals": [_interval(START, END, 61, "estimated")]},
            ],
            "comfort": [{"observed_at": START, "temperature_tenths_c": 195, "humidity_tenths_percent": 574, "quality": "measured"}],
        }

    def read(self, scope, credentials):
        return self.energy if scope == "energy" else super().read(scope, credentials)


@pytest.fixture
def house(tmp_path):
    bridge = HouseBridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": bridge})
    world.clock.now = REFERENCE
    bridge.clock = world.clock
    core = world.build()
    core.start()
    core.connectors.link("home", {"address": "https://example.invalid", "token": "fake"})
    yield world, core, bridge, atlas_core_link.CoreLink(world.client())
    world.close()


def post(link, path, form):
    return atlas_home_web.handle(path, form, link, None).decode()


def hidden(page, action):
    form = page.split(f"action='{action}'>", 1)[1].split("</form>", 1)[0]
    return dict(re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", form))


def test_the_panel_keeps_device_readings_out_of_the_whole_home_and_labels_quality(house):
    _, _, bridge, link = house
    page = atlas_home_web.house_page(link).decode()
    for text in (
        "Source: connected home bridge",
        "Whole home: 710 Wh measured</strong>, 0 Wh estimated. Quality: incomplete (no reading for 1 h 0 min)",
        "<td>heater</td><td>220 Wh measured</td>",
        "<td>fan</td><td>0 Wh measured</td><td>61 Wh estimated</td><td>estimated/incomplete",
        "not added to the whole-home figure",
        "19.5 C, humidity 57.4 %",
        "No completed measured day",
        "heating, target 19.0 C",
        "No heating schedule is running.",
    ):
        assert text in page, text
    assert "991 Wh" not in page and "EUR" not in page.split("<h3>Completed days")[1].split("<form")[0]
    assert bridge.applied == 0


def test_a_completed_day_costs_unknown_without_a_tariff_and_an_exact_estimate_with_one(house):
    _, _, bridge, link = house
    day, next_day = "2026-12-16T00:00:00+00:00", "2026-12-17T00:00:00+00:00"
    bridge.energy = {"starts_at": day, "ends_at": next_day, "intervals": [_interval(day, next_day, 2500)]}
    page = atlas_home_web.house_page(link).decode()
    assert "2026-12-16: 2500 Wh measured. Cost: unknown (no tariff entered)." in page
    assert "Cost: 2.5 kWh x EUR 0.30 = EUR 0.75 estimate." in atlas_home_web.house_page(link, "0.30").decode()
    refused = atlas_home_web.house_page(link, "0,30<b>").decode()
    assert "tariff was not understood" in refused and "Cost: unknown" in refused and "<b>" not in refused


def test_preview_changes_nothing_then_set_gives_a_receipt_and_undo_restores(house):
    _, _, bridge, link = house
    preview = post(link, "/house/preview", {"device": "living", "target": "21.5"})
    assert "target 19.0 C to <strong>21.5 C</strong>. Nothing has changed yet." in preview and bridge.applied == 0
    form = hidden(preview, "/house/set")
    done = post(link, "/house/set", form)
    action_id = hidden(done, "/house/undo")["action_id"]
    assert f"Receipt {action_id}" in done and bridge.target == 215 and bridge.applied == 1
    post(link, "/house/set", form)  # the same confirmed form again changes nothing more
    assert bridge.applied == 1
    assert any(item["action_id"] == action_id for item in link.receipts_page()["receipts"])
    assert "Undone." in post(link, "/house/undo", {"action_id": action_id})
    assert bridge.target == 190 and bridge.applied == 2


def test_a_preview_of_an_older_device_state_is_refused(house):
    _, _, bridge, link = house
    form = hidden(post(link, "/house/preview", {"device": "living", "target": "21.5"}), "/house/set")
    bridge.target, bridge.version = 200, bridge.version + 1
    assert "Not changed" in post(link, "/house/set", form)
    assert bridge.target == 200 and bridge.applied == 0


def test_the_link_sends_only_the_four_previewed_thermostat_fields(house):
    _, _, bridge, link = house
    payload = {"id": "living", "version": "1", "expected_tenths_c": 190, "target_tenths_c": 215}
    assert link.heating_set(payload | {"scheduled_owner": "client-mac-0001"}, "web-heat-" + "a" * 24) is None
    assert link.heating_set(payload, "other-key") is None
    assert bridge.applied == 0


def test_a_scheduled_target_applies_at_19_31_and_stop_ends_the_program(house):
    world, core, bridge, link = house
    shown = atlas_home_web.house_page(link).decode()
    form = hidden(shown, "/house/arm") | {"weekday": "4", "time": "19:31", "zone": "Europe/Amsterdam", "target": "21.5"}
    armed = post(link, "/house/arm", form)
    assert "Schedule started." in armed and "Heating schedule running." in armed and bridge.applied == 0
    world.clock.advance(60)
    core.heating_schedule.tick()
    assert bridge.applied == 1 and bridge.target == 215
    running = atlas_home_web.house_page(link).decode()
    assert "Last scheduled change: confirmed." in running
    stopped = post(link, "/house/stop", hidden(running, "/house/stop"))
    assert "Schedule stopped." in stopped and "No heating schedule is running." in stopped
    core.heating_schedule.tick()
    assert bridge.applied == 1


def test_the_served_routes_need_the_sign_in_cookie(house, tmp_path):
    _, _, bridge, link = house
    docs = tmp_path / "site-docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)
    site.core_link, site.core_fetch, site.core_post = link, link.fetch, link.post
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:

        def request(method, path, body=None, cookie=True):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
            headers = {"Host": "127.0.0.1", "Content-Type": "application/x-www-form-urlencoded"}
            if cookie:
                headers["Cookie"] = f"{atlas_web.COOKIE}={site.token}"
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            return response.status, response.read().decode()

        assert request("GET", "/house?view=records", cookie=False)[0] == 403
        status, page = request("GET", "/house?tariff=0.30")
        assert status == 200 and "Whole home: 710 Wh measured" in page
        body = urlencode({"device": "living", "target": "21.5"})
        assert request("POST", "/house/preview", body, cookie=False)[0] == 403
        status, page = request("POST", "/house/preview", body)
        assert status == 200 and "Nothing has changed yet." in page and bridge.applied == 0
    finally:
        server.shutdown()
        server.server_close()
        site.close()


def test_the_armed_schedule_card_reads_back_the_saved_slot_after_a_core_reopen(house):
    world, core, _, link = house
    form = hidden(atlas_home_web.house_page(link).decode(), "/house/arm") | {"weekday": "4", "time": "19:31", "zone": "Europe/Amsterdam", "target": "21.5"}
    post(link, "/house/arm", form)
    core.close()
    reopened = world.build()
    reopened.start()
    again = atlas_core_link.CoreLink(world.client())
    status = again.fetch("/v1/home/heating-schedule")
    assert status["zone"] == "Europe/Amsterdam" and status["slots"] == [{"weekday": 4, "minute": 19 * 60 + 31, "target": 215}]
    page = atlas_home_web.house_page(again).decode()
    assert "<li>Thursday 19:31 (Europe/Amsterdam), target 21.5 C</li>" in page
    assert "Device living. Expires 2026-12-24T18:30:00+00:00." in page


def test_each_device_and_the_indoor_readings_are_shown_over_two_days_with_gaps_stated(house):
    _, _, bridge, link = house
    first, second, end = "2026-12-15T00:00:00+00:00", "2026-12-16T00:00:00+00:00", "2026-12-17T00:00:00+00:00"
    bridge.energy = {
        "starts_at": first,
        "ends_at": end,
        "intervals": [_interval(first, second, 900), _interval(second, end, 800)],
        "devices": [
            {"id": "heater", "intervals": [_interval(first, second, 310), _interval(second, end, 420)]},
            {"id": "fan", "intervals": [_interval(first, second, 55), _interval(second, end, 66, "estimated")]},
        ],
        "comfort": [
            {"observed_at": "2026-12-15T08:00:00+00:00", "temperature_tenths_c": 182, "humidity_tenths_percent": 601, "quality": "estimated"},
            {"observed_at": "2026-12-16T09:00:00+00:00", "temperature_tenths_c": 197, "humidity_tenths_percent": 540, "quality": "measured"},
        ],
    }
    page = atlas_home_web.house_page(link).decode()
    heater, fan = page.split("<h4>heater</h4>")[1].split("<h4>fan</h4>")
    assert "2026-12-15 (UTC): 310 Wh, measured, complete day" in heater and "2026-12-16 (UTC): 420 Wh, measured, complete day" in heater
    assert "2026-12-15 (UTC): 55 Wh, measured, complete day" in fan and "2026-12-16 (UTC): no complete measured day" in fan
    assert "2026-12-15T08:00:00+00:00: 18.2 C, humidity 60.1 % <small>(estimated)</small>" in page
    assert "2026-12-16T09:00:00+00:00: 19.7 C, humidity 54.0 % <small>(measured)</small>" in page
    assert "aria-label='Indoor temperature, 2 readings, lowest 18.2 C, highest 19.7 C'" in page and "<polyline" not in page  # dots, never joined
    assert "not shown" not in page and "No indoor reading on" not in page


def test_bounded_device_days_and_readings_say_how_many_were_left_out(house):
    _, _, bridge, link = house
    days = [f"2026-12-{number:02d}T00:00:00+00:00" for number in range(7, 17)]
    bridge.energy = {
        "starts_at": days[0],
        "ends_at": days[-1],
        "intervals": [],
        "devices": [{"id": "heater", "intervals": []}],
        "comfort": [{"observed_at": day, "temperature_tenths_c": 190, "humidity_tenths_percent": 500, "quality": "measured"} for day in days[:-1]],
    }
    page = atlas_home_web.house_page(link).decode()
    assert "2 earlier day(s) of this window not shown." in page and "2 earlier reading(s) not shown." in page
    assert page.count("no complete measured day") == 7 and "2026-12-08 (UTC)" not in page


def test_the_chart_marks_measured_days_and_two_tariffs_are_compared_exactly(house):
    _, _, bridge, link = house
    day, next_day = "2026-12-16T00:00:00+00:00", "2026-12-17T00:00:00+00:00"
    bridge.energy = {"starts_at": day, "ends_at": next_day, "intervals": [_interval(day, next_day, 2500)]}
    page = atlas_home_web.house_page(link, "0.30", compare_tariff="0.25").decode()
    assert "<title>2026-12-16: 2500 Wh measured</title>" in page
    assert "<td>EUR 0.30</td><td>EUR 0.75</td>" in page and "<td>EUR 0.25</td><td>EUR 0.63</td>" in page
    assert "Difference (second minus first): EUR -0.12." in page
    assert "Cost comparison" not in atlas_home_web.house_page(link, "0.30").decode()
