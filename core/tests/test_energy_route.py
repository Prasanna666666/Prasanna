"""UC-052: the actual /house owner workflow uses a signed Core and synthetic home meter, without changing a device."""

import re
from urllib.parse import urlencode

import atlas_core_link
import atlas_web
import pytest
from test_home_devices import _interval, house  # noqa: F401
from test_site_sessions import CHROMIUM
from test_web_compare_and_filters import Website


def test_energy_schedule_comparison_uses_only_same_device_measured_dates_and_current_tariff(house):  # noqa: F811
    world, core, bridge, link = house
    first, second, third, end = [f"2026-12-{day}T00:00:00+00:00" for day in (14, 15, 16, 17)]
    bridge.energy = {
        "starts_at": first,
        "ends_at": end,
        "intervals": [_interval(first, second, 2000), _interval(second, third, 3000), _interval(third, end, 1000)],
        "devices": [
            {
                "id": "living",
                "intervals": [_interval(first, second, 1000), _interval(second, third, 600, "estimated"), _interval(third, end, 0)],
            }
        ],
    }
    query = {
        "energy_meter": "device:living",
        "energy_from": "2026-12-14",
        "energy_to": "2026-12-16",
        "tariff": "0.25",
        "energy_tariff_source": "Synthetic December bill",
        "energy_tariff_date": "2026-12-01",
        "energy_watts": "1000",
        "energy_usual": "4",
        "energy_proposed": "2",
    }
    web = Website(world.docs, link)
    try:
        assert "Energy analysis filters" in web.call("GET", "/house?view=records")
        page = web.call("GET", "/house?" + urlencode(query))
        assert "1 kWh<small>Complete measured days only • 2 of 3" in page
        assert "600 Wh estimated" in page and "Synthetic December bill (2026-12-01)" in page
        assert "usual 12 kWh; proposed 6 kWh" in page
        assert "actual 1 kWh; scenario 4 kWh. Usual assumption 8 kWh" in page
        assert "actual EUR 0.25; usual assumption EUR 2.00; proposed assumption EUR 1.00" in page
        assert "<td>2026-12-14</td><td>1</td><td>4</td><td>2</td>" in page
        assert "<td>2026-12-15</td><td>Unavailable</td>" in page
        analysis = page.split("aria-label='Energy analysis filters'", 1)[1].split("Full report context (not the selected analysis)", 1)[0]
        assert "2026-12-15: no complete measured reading" in analysis  # accessible chart gap marker
        assert "<li>2026-12-15: no complete measured day" not in analysis  # no duplicated daily notice
        assert "1 selected date(s) lack complete measurement" in analysis
        assert "<td>2026-12-16</td><td>0</td><td>4</td><td>2</td>" in page

        updated = web.call("GET", "/house?" + urlencode(query | {"energy_proposed": "1", "tariff": "0.40"}))
        assert "actual 1 kWh; scenario 2 kWh. Usual assumption 8 kWh" in updated
        assert "actual EUR 0.40; usual assumption EUR 3.20; proposed assumption EUR 0.80" in updated
        assert "confirmed savings" in updated and "comparison does not establish cause" in updated

        rate = web.call("GET", "/house?" + urlencode(query | {"energy_tariff_from": "2026-12-14", "energy_tariff_to": "2026-12-14"}))
        assert "1 of 2 complete measured date(s) included in cost" in rate
        assert "actual EUR 0.25; usual assumption EUR 1.00; proposed assumption EUR 0.50" in rate
        assert "Rate period 2026-12-14 to 2026-12-14 (owner-entered)" in rate

        gap = web.call("GET", "/house?" + urlencode(query | {"energy_from": "2026-12-15", "energy_to": "2026-12-15"}))
        assert "No complete measured dates for this device, so the actual comparison is unavailable." in gap
        assert "actual EUR" not in gap
        invalid = web.call("GET", "/house?" + urlencode(query | {"tariff": "-1"}))
        assert "No calculation shown for invalid values" in invalid and "actual EUR" not in invalid

        core.connectors.unlink("home")
        disconnected = web.call("GET", "/house?" + urlencode(query))
        assert "Energy report unavailable" in disconnected and "actual 1 kWh" not in disconnected
        assert bridge.target == 190 and bridge.applied == 0
        assert core.heating_schedule.status() == {"state": "not_armed"}
    finally:
        web.close()


def _map_form(page):
    block = page.split("action='/house/room-map'", 1)[1].split("</form>", 1)[0]
    return dict(re.findall(r"name='(revision|review)' value='([^']+)'", block))


def test_reviewed_room_assignments_persist_and_hold_when_the_bridge_link_changes(house):  # noqa: F811
    world, core, bridge, link = house
    first, end = "2026-12-16T00:00:00+00:00", "2026-12-17T00:00:00+00:00"
    bridge.energy = {
        "starts_at": first,
        "ends_at": end,
        "intervals": [_interval(first, end, 2500)],
        "devices": [
            {"id": "living", "intervals": [_interval(first, end, 1200)]},
            {"id": "fan", "intervals": [_interval(first, end, 200)]},
        ],
        "comfort": [{"observed_at": first, "temperature_tenths_c": 190, "humidity_tenths_percent": 530, "quality": "measured"}],
    }
    web = Website(world.docs, link)
    try:
        shown = web.call("GET", "/house?view=records")
        updated = web.call("POST", "/house/room-map", _map_form(shown) | {"device": "living", "room": "Living room", "op": "assign", "reviewed": "yes"})
        assert "Room assignment saved. No device changed." in updated
        updated = web.call("POST", "/house/room-map", _map_form(updated) | {"device": "fan", "room": "living room", "op": "assign", "reviewed": "yes"})
        assert "Room assignment saved. No device changed." in updated
        query = "/house?" + urlencode({"energy_meter": "saved-room:Living room"})
        room = web.call("GET", query)
        assert "Living room · owner-reviewed room" in room and "2 of 2 mapped meters in this report" in room
        assert "1.2 kWh" in room and "0.2 kWh" in room and "1.4 kWh" not in room
        assert "Selected-date indoor comfort (whole home)" in room and "1 of 1 selected date(s) have at least one measured observation" in room

        before = link.household("/v1/home/energy-rooms", None)["result"]
        assert "Room (your temporary grouping)" in room and "Group device meters by a room" in room
        temporary = web.call(
            "GET",
            "/house?" + urlencode({"energy_meter": "room", "energy_room": "Trial", "energy_room_device": ["device:living", "device:fan"]}, doseq=True),
        )
        assert "Trial · your grouping" in temporary and "1.2 kWh" in temporary and "0.2 kWh" in temporary
        assert link.household("/v1/home/energy-rooms", None)["result"] == before
        for op in ("", "other"):
            failed = web.call("POST", "/house/room-map", _map_form(room) | {"device": "living", "room": "", "op": op, "reviewed": "yes"})
            assert "Room assignment not saved" in failed
            assert link.household("/v1/home/energy-rooms", None)["result"] == before
        stale = web.call("POST", "/house/room-map", _map_form(shown) | {"device": "living", "room": "Attic", "op": "assign", "reviewed": "yes"})
        assert "Room assignment not saved" in stale
        assert link.household("/v1/home/energy-rooms", None)["result"] == before

        web.close()
        core.close()
        reopened = world.build()
        reopened.start()
        new_link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, new_link)
        assert new_link.household("/v1/home/energy-rooms", None)["result"] == before
        assert "Living room · owner-reviewed room" in web.call("GET", query)

        # The owner reconnects a different bridge. Old labels are no longer treated as current.
        reopened.connectors.unlink("home")
        reopened.connectors.link("home", {"address": "https://new-example.invalid", "token": "fake"})
        page = web.call("GET", "/house?view=records")
        assert "Previous assignments are held" in page
        held = new_link.household("/v1/home/energy-rooms", None)["result"]
        assert held["assignments"] == [] and len(held["held_assignments"]) == 2
        assert all(row["room"] == "Living room" for row in held["held_assignments"])
        updated = web.call("POST", "/house/room-map", _map_form(page) | {"device": "living", "room": "New room", "op": "assign", "reviewed": "yes"})
        assert "Room assignment saved" in updated and "Held previous-link labels (not used in analysis)" in updated
        active = new_link.household("/v1/home/energy-rooms", None)["result"]
        assert [row["room"] for row in active["assignments"]] == ["New room"]
        assert active["held_assignments"] == held["held_assignments"]
        assert "Living room (saved room)" not in updated
        assert bridge.target == 190 and bridge.applied == 0
    finally:
        web.close()


def test_energy_analysis_marks_only_an_observed_high_usage_day(house):  # noqa: F811
    world, _core, bridge, link = house
    days = [f"2026-12-{day}T00:00:00+00:00" for day in (13, 14, 15, 16, 17)]
    bridge.energy = {
        "starts_at": days[0],
        "ends_at": days[-1],
        "intervals": [_interval(a, b, wh) for a, b, wh in zip(days, days[1:], (1000, 1000, 1000, 4000), strict=False)],
    }
    web = Website(world.docs, link)
    try:
        page = web.call("GET", "/house?view=records")
        assert "2026-12-16: 4000 Wh, more than twice the median" in page
        assert "Observed comparison only. Weather, occupancy and causes are unknown." in page
        assert "2026-12-13: 1000 Wh, more than twice the median" not in page
        assert bridge.applied == 0
    finally:
        web.close()


SHOW = "document.querySelectorAll('.own-form').forEach(e => { e.hidden = false; e.className = ''; })"  # the page's own form, which waits behind the chat line


@pytest.mark.skipif(CHROMIUM is None, reason="usable local Chromium not installed")
def test_owner_uses_real_browser_to_save_room_and_edit_schedule_comparison(house):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    world, _core, bridge, link = house
    first, end = "2026-12-16T00:00:00+00:00", "2026-12-17T00:00:00+00:00"
    bridge.energy = {
        "starts_at": first,
        "ends_at": end,
        "intervals": [_interval(first, end, 2500)],
        "devices": [{"id": "living", "intervals": [_interval(first, end, 1000)]}],
    }
    web = Website(world.docs, link)
    url = f"http://127.0.0.1:{web.server.server_port}"
    try:
        with playwright.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=CHROMIUM)
            context = browser.new_context(viewport={"width": 390, "height": 900})
            context.add_cookies([{"name": atlas_web.COOKIE, "value": web.site.token, "url": url}])
            page = context.new_page()
            assert page.goto(url + "/house?view=records").status == 200
            page.evaluate(SHOW)  # the card's own forms wait behind the chat line
            page.get_by_text("Saved rooms · review meter assignments").click()
            page.locator("form[aria-label='Review energy meter room assignment']").locator("[name=device]").select_option("living")
            page.fill("[name=room]", "Living room")
            page.get_by_role("button", name="Save reviewed room assignment").click()
            page.get_by_text("Room assignment saved").wait_for(timeout=10_000)  # the page changes in place
            page.evaluate(SHOW)
            page.locator("details").evaluate_all("all => all.forEach(d => { d.open = true; })")  # each part waits behind its own name
            page.select_option("[name=energy_meter]", "device:living")
            page.fill("[name=energy_watts]", "1000")
            page.fill("[name=energy_usual]", "4")
            page.fill("[name=energy_proposed]", "1")
            page.get_by_role("button", name="Update analysis only").click()
            page.get_by_text("actual 1 kWh; scenario 1 kWh").first.wait_for(state="attached", timeout=10_000)  # the page changes in place
            assert bridge.applied == 0
            browser.close()
    finally:
        web.close()
