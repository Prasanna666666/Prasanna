"""UC-037: the Core routes for place reminders, off by default, with synthetic positions."""

from __future__ import annotations

import atlas_setup_web

from atlas_core import contracts
from atlas_core.location_triggers import LocationTriggers


def test_the_request_contracts_accept_the_website_forms():
    for form in ({"action": "add", "lat": "51.5", "lon": "-0.1", "radius_m": "200", "on": "arrive"}, {"action": "turn_off"}):
        contracts.validate("LocationTriggerSettings", atlas_setup_web.place_body(form), "1.1")
    contracts.validate("LocationFix", atlas_setup_web.fix_body({"lat": "1", "lon": "2", "accuracy_m": "5"}), "1.1")


def test_status_carries_no_coordinates_and_the_script_runs_only_while_on():
    places = LocationTriggers()
    owner = {"owner_active": lambda: True}
    places.configure({"action": "add", "lat": 51.5, "lon": -0.1, "radius_m": 200, "on": "arrive"}, **owner)
    off = places.status()
    contracts.validate("LocationTriggerList", off, "1.1")
    assert "51.5" not in str(off) and "<script>" not in atlas_setup_web._places_card(off)
    on = places.configure({"action": "enable", "id": "place1", "acknowledged_version": off["disclosure_version"]}, **owner)
    assert "watchPosition" in atlas_setup_web._places_card(on)
    assert "watchPosition" not in atlas_setup_web._places_card(places.configure({"action": "turn_off"}, **owner))
