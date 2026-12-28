"""UC-052 synthetic report to visible read-only filters, no hardware or Internet."""

from copy import deepcopy
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import parse_qs

import pytest
from atlas_energy_web import render

from atlas_core.energy_analysis import Scenario, cost_estimate, report_evidence, select_days
from atlas_core.home_energy import EnergyReportError


def report():
    def meter(measured_wh, estimated_wh, measured_seconds, estimated_seconds, missing_seconds, days):
        return {
            "measured_wh": measured_wh,
            "estimated_wh": estimated_wh,
            "measured_seconds": measured_seconds,
            "estimated_seconds": estimated_seconds,
            "missing_seconds": missing_seconds,
            "measured_days": [{"day": day, "energy_wh": wh} for day, wh in days],
        }

    return {
        "status": "available",
        "summary": {
            "starts_at": "2026-12-10T00:00:00+00:00",
            "ends_at": "2026-12-13T00:00:00+00:00",
            **meter(8500, 3200, 172800, 43200, 43200, [("2026-12-10", 4000), ("2026-12-12", 4500)]),
            "devices": [
                {"id": "bed-heater", **meter(1000, 800, 86400, 86400, 86400, [("2026-12-10", 1000)])},
                {"id": "living-heater", **meter(2100, 0, 172800, 0, 86400, [("2026-12-10", 2100), ("2026-12-12", 0)])},
            ],
        },
    }


class Form(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.forms = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            self.forms.append(dict(attrs))


def test_view_keeps_estimates_gaps_and_meter_totals_separate():
    original = report()
    before = deepcopy(original)
    view = render(original, {})
    assert "8.5 kWh" in view and "2 of 3" in view
    assert "3200 Wh estimated" in view
    assert "No reading for 12 h" in view
    assert "2026-12-11: no complete measured reading" in view
    assert "bed-heater" in view and "living-heater" in view
    assert original == before
    assert Form(view).forms == [{"method": "get", "action": "/house", "aria-label": "Energy analysis filters"}]


def test_filtered_measured_meter_days_and_exact_tariff_recompute():
    selection = parse_qs(
        "energy_meter=device%3Abed-heater&energy_from=2026-12-10&energy_to=2026-12-11&tariff=0.25&energy_tariff_source=December+invoice&energy_tariff_date=2026-12-01"
    )
    view = render(report(), selection)
    assert "1 kWh" in view and "1 of 2" in view
    assert "EUR 0.25" in view and "December invoice (2026-12-01)" in view
    assert "800 Wh estimated" in view and "entire report only" in view
    assert "2026-12-12: no complete measured reading" not in view
    selection["tariff"] = ["0.40"]
    updated = render(report(), selection)
    assert "EUR 0.40" in updated and "EUR 0.25" not in updated


def test_room_is_explicit_temporary_grouping_and_never_aggregates_devices():
    room = parse_qs("energy_meter=room&energy_room=Upstairs&energy_room_device=device%3Abed-heater&energy_room_device=device%3Aliving-heater")
    view = render(report(), room)
    assert "Upstairs · your grouping" in view and "Meters stay separate" in view
    assert "1 kWh" in view and "2.1 kWh" in view
    assert "3.1 kWh" not in view
    room["energy_room_device"] = ["device:unknown"]
    invalid = render(report(), room)
    assert "Invalid filter" in invalid and "meter-card" not in invalid


def test_complete_zero_day_is_real_zero_not_gap():
    view = render(report(), parse_qs("energy_meter=device%3Aliving-heater&energy_from=2026-12-12&energy_to=2026-12-12&tariff=0.29"))
    assert "0 kWh" in view and "1 of 1" in view
    assert "EUR 0.00" in view and "no complete measured reading" not in view
    gap = render(report(), parse_qs("energy_meter=device%3Aliving-heater&energy_from=2026-12-11&energy_to=2026-12-11&tariff=0.29"))
    assert "Unavailable" in gap and "0 of 1" in gap
    assert "EUR 0.00" not in gap


def test_schedule_scenario_compares_only_actual_complete_days_and_updates_what_if():
    query = parse_qs("energy_meter=device%3Abed-heater&energy_watts=1000&energy_usual=4&energy_proposed=2")
    schedule = {"state": "armed", "device": "bed-heater", "expires": "2026-12-17T00:00:00Z"}
    view = render(report(), query, schedule=schedule)
    assert "usual 12 kWh; proposed 6 kWh" in view
    assert "actual 1 kWh; scenario 2 kWh" in view and "Missing days excluded" in view
    assert "not evidence that a heater consumed energy" in view
    assert "heating command or confirmed savings" in view
    query["energy_proposed"] = ["1"]
    changed = render(report(), query, schedule=schedule)
    assert "usual 12 kWh; proposed 3 kWh" in changed
    assert "actual 1 kWh; scenario 1 kWh" in changed
    query["energy_meter"] = ["whole"]
    assert "whole-home and room-group totals are not comparable" in render(report(), query)


@pytest.mark.parametrize(
    "query",
    [
        {"energy_from": ["2026-12-09"]},
        {"energy_from": ["2026-12-12"], "energy_to": ["2026-12-10"]},
        {"tariff": ["-1"]},
        {"energy_watts": ["50001"], "energy_usual": ["2"], "energy_proposed": ["1"]},
        {"energy_watts": ["1000"], "energy_usual": ["25"], "energy_proposed": ["1"]},
        {"energy_watts": ["1000"]},
        {"energy_meter": ["device:missing"]},
    ],
)
def test_invalid_date_tariff_scenario_never_fabricates_result(query):
    assert "role='alert'" in render(report(), query)
    assert "class='big'" not in render(report(), query)


def test_disconnected_and_invalid_report_never_display_old_readings():
    for value in (None, {"status": "not_connected", "summary": report()["summary"]}, {"status": "unavailable"}):
        view = render(value, {})
        assert "Energy report unavailable" in view and "8.5 kWh" not in view
    malformed = report()
    malformed["summary"]["measured_days"].append({"day": "2026-12-11", "energy_wh": 999999})
    assert "Energy report unavailable" in render(malformed, {})


def test_owner_labels_and_reference_are_escaped():
    view = render(report(), {"tariff": ["0.30"], "energy_tariff_source": ["<b>bill</b>"]})
    assert "&lt;b&gt;bill&lt;/b&gt;" in view and "<b>bill</b>" not in view


def test_decimal_rounding_and_partial_report_boundaries():
    assert cost_estimate(Decimal("1.005"), Decimal("1")) == Decimal("1.01")
    assert Scenario.parse("1200.5", "1.5", "0.5").for_days(2) == (Decimal("3.6015"), Decimal("1.2005"))
    evidence = report_evidence(report())
    assert evidence is not None
    selected = select_days(evidence.meters[0], evidence.select("2026-12-11", "2026-12-11"))
    assert selected.actual == () and len(selected.missing) == 1
    with pytest.raises(EnergyReportError):
        evidence.select("2026-12-10", "2026-12-13")


def test_real_browser_get_update_recomputes_selected_dates():
    """Exercise form serialization and actual DOM with intercepted synthetic local responses."""
    import shutil
    import subprocess
    from urllib.parse import urlparse

    playwright = pytest.importorskip("playwright.sync_api")
    chromium = shutil.which("chromium")
    if chromium is None or subprocess.run([chromium, "--version"], capture_output=True, check=False).returncode:
        pytest.skip("usable local Chromium not installed")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium)
        page = browser.new_page(viewport={"width": 390, "height": 900})

        def respond(route):
            request = route.request
            assert request.method == "GET"
            assert urlparse(request.url).path == "/house"
            query = parse_qs(urlparse(request.url).query)
            route.fulfill(status=200, content_type="text/html", body=render(report(), query))

        page.route("https://atlas.example.invalid/house**", respond)
        assert page.goto("https://atlas.example.invalid/house?view=records").status == 200
        page.select_option("[name=energy_meter]", "device:bed-heater")
        page.fill("[name=energy_from]", "2026-12-10")
        page.fill("[name=energy_to]", "2026-12-10")
        page.get_by_text("Tariff and source").click()
        page.fill("[name=tariff]", "0.29")
        page.fill("[name=energy_tariff_source]", "Synthetic bill")
        page.get_by_role("button", name="Update analysis only").click()
        assert "1 kWh" in page.locator(".meter-card").inner_text()
        assert "EUR 0.29" in page.locator(".meter-card").inner_text()
        assert "Synthetic bill" in page.locator(".meter-card").inner_text()
        assert "1 of 1" in page.locator(".meter-card").inner_text()
        assert "energy_meter=device%3Abed-heater" in page.url
        browser.close()


def test_house_withholds_room_associations_if_revision_changes_during_report():
    import atlas_home_web

    class Link:
        reads = 0

        def fetch(self, path):
            return report() if path == atlas_home_web.ENERGY_PATH else None

        def household(self, path, body):
            assert path == "/v1/home/energy-rooms" and body is None
            self.reads += 1
            return {
                "result": {
                    "revision": self.reads,
                    "state": "ready",
                    "review": f"fixture-{self.reads}",
                    "assignments": [{"device": "bed-heater", "room": "Fixture room", "reviewed_on": "2026-12-10"}],
                }
            }

    link = Link()
    page = atlas_home_web.house_page(link, energy_query={"energy_meter": ["saved-room:Fixture room"]}).decode()
    assert link.reads == 2
    assert "Room assignments changed while this report was read" in page
    assert "Save reviewed room assignment" not in page
