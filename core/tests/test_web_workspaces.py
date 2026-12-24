"""Travel and Home & Energy workspaces through the website's real Handler over a real Core: synthetic records only."""

from __future__ import annotations

import http.server
import sys
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
import pytest
from test_operations_api import OpsWorld

from atlas_core.records import Record


@pytest.fixture
def web(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    docs = tmp_path / "web-docs"
    docs.mkdir()
    site = atlas_web.Site(docs)
    link = atlas_core_link.CoreLink(world.client())
    site.core_link, site.core_fetch, site.core_post = link, link.fetch, link.post
    monkeypatch.setattr(atlas_web.Handler, "site", site, raising=False)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path: str) -> str:
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}{path}", headers={"Cookie": f"{atlas_web.COOKIE}={site.token}"})
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read().decode()

    try:
        yield core, get
    finally:
        server.shutdown()
        server.server_close()
        world.close()


def test_travel_shows_trip_cards_the_chosen_itinerary_and_checklist_from_records(web):
    core, get = web
    assert "No trip records yet." in get("/travel")
    core.edits.create(Record("trip-a", "travel", "2027-01-10", "Synthetic Alpha", {"starts": "2027-01-10T08:00:00+01:00"}))
    core.edits.create(
        Record(
            "trip-b",
            "travel",
            "2027-02-01",
            "Synthetic <Beta>",
            {
                "starts": "2027-02-01T09:00:00+01:00",
                "ends": "2027-02-03T18:00:00+01:00",
                "booking": "REF-SYN",
                "route_checked": "yes",
                "packing_checklist": "1\tDocuments\tpass\n0\tcoat",
            },
        )
    )
    core.edits.create(Record("cal-1", "calendar", "2027-02-02", "Synthetic museum", {"starts": "2027-02-02T10:30:00+01:00"}))
    page = get("/travel?trip=trip-b")
    for text in (
        "href='/travel?trip=trip-b' aria-current='true'",
        "Synthetic &lt;Beta&gt;",
        "Day 2, Tue 2027-02-02",
        "10:30 Synthetic museum (calendar)",
        "Day 3, Wed 2027-02-03",
        "1 of 4 checks done",
        "Booking: REF-SYN",
        "Packing: 1 of 2 packed.",
        "Documents: not recorded",
    ):
        assert text in page, text
    assert "Synthetic <Beta>" not in page
    assert "Day 1, Sun 2027-01-10" in get("/travel")


def test_house_shows_inventory_dates_in_order_and_says_so_when_there_are_none(web):
    core, get = web
    page = get("/house")
    assert "No inventory records yet." in page and "The Core did not return the energy report." in page
    core.edits.create(Record("inv-1", "inventory", "2026-12-01", "Synthetic boiler", {"repair_due": "2027-03-01", "location": "attic"}))
    core.edits.create(Record("inv-2", "inventory", "2026-12-01", "Synthetic kettle", {"warranty_until": "2027-01-05"}))
    core.edits.create(Record("inv-3", "inventory", "2026-12-01", "Synthetic lamp", {}))
    page = get("/house?tariff=0.30&compare=0.25")
    assert page.index("2027-01-05</strong> Warranty ends: Synthetic kettle") < page.index("2027-03-01</strong> Repair due: Synthetic boiler (attic)")
    assert "<h3>No date recorded</h3><ul><li>Synthetic lamp</li>" in page
