"""Travel and Home & Energy workspaces through the website's real Handler over a real Core: synthetic records only."""

from __future__ import annotations

import http.server
import re
import sys
import threading
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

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

    def post(path: str, data: dict[str, str]) -> str:
        headers = {"Cookie": f"{atlas_web.COOKIE}={site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}{path}", data=urlencode(data).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read().decode()

    try:
        yield core, get, post
    finally:
        server.shutdown()
        server.server_close()
        world.close()


def test_travel_shows_trip_cards_the_chosen_itinerary_and_checklist_from_records(web):
    core, get, _post = web
    assert "No trip records yet." in get("/travel?view=records")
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
        "<a class='back' href='/pages/travel'>",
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
    assert "Day 1, Sun 2027-01-10" in get("/travel?trip=trip-a")


def test_house_shows_inventory_dates_in_order_and_says_so_when_there_are_none(web):
    core, get, _post = web
    page = get("/house?view=records")
    assert "No inventory records yet." in page and "The Core did not return the energy report." in page
    core.edits.create(Record("inv-1", "inventory", "2026-12-01", "Synthetic boiler", {"repair_due": "2027-03-01", "location": "attic"}))
    core.edits.create(Record("inv-2", "inventory", "2026-12-01", "Synthetic kettle", {"warranty_until": "2027-01-05"}))
    core.edits.create(Record("inv-3", "inventory", "2026-12-01", "Synthetic lamp", {}))
    page = get("/house?tariff=0.30&compare=0.25")
    assert page.index("2027-01-05</strong> Warranty ends: Synthetic kettle") < page.index("2027-03-01</strong> Repair due: Synthetic boiler (attic)")
    assert "<h3>No date recorded</h3><ul><li>Synthetic lamp</li>" in page


def _form_for(page: str, item: str) -> dict[str, str]:
    """The hidden fields of the page's own tick form for one item, exactly as the owner's browser would send them."""
    for block in re.findall(r"<form method='post' action='/travel/tick'[^>]*>(.*?)</form>", page):
        fields = dict(re.findall(r"<input type='hidden' name='(\w+)' value='([^']*)'>", block))
        if fields.get("item") == item:
            return fields
    raise AssertionError(f"no tick form for {item}")


def test_a_tick_on_a_saved_trip_is_shown_undone_and_an_unknown_item_is_refused(web):
    core, get, post = web
    core.edits.create(
        Record(
            "trip-c",
            "travel",
            "2027-03-01",
            "Synthetic Gamma",
            {
                "starts": "2027-03-01T09:00:00+01:00",
                "ends": "2027-03-02T18:00:00+01:00",
                "route_checked": "no",
                "packing_checklist": "0\tDocuments\tpass\n0\tcoat",
            },
        )
    )
    page = get("/travel?trip=trip-c")
    assert "Route: not checked" in page and "Tick Route" in page and "Tick coat" in page
    before = core.edits.get("trip-c", domain="travel")

    # an item that is not on the checklist is refused: nothing is sent, the record and its version stay as they were
    refused = post("/travel/tick", dict(_form_for(page, "check:route_checked"), item="check:journey_status"))
    assert "That item is not on this trip" in refused and "Ticked:" not in refused
    assert core.edits.get("trip-c", domain="travel").version == before.version
    assert post("/travel/tick", dict(_form_for(page, "check:route_checked"), item="pack:9")).count("Nothing was ticked") == 1
    assert core.edits.get("trip-c", domain="travel").record.fields["route_checked"] == "no"

    # a real tick: the Core saves it as a reviewed change, the page shows the time and the undo
    reply = post("/travel/tick", _form_for(page, "check:route_checked"))
    assert "Ticked: Route, at " in reply and "Undo this tick" in reply
    assert core.edits.get("trip-c", domain="travel").record.fields["route_checked"] == "yes"
    after_tick = get("/travel?trip=trip-c")
    assert "Route: checked" in after_tick and "Tick Route" not in after_tick
    action_id = re.search(r"name='action_id' value='([0-9a-f]{16})'", reply).group(1)

    # the same page cannot tick twice: the version moved on, so the old form is refused as stale
    assert "The trip changed since this page was opened" in post("/travel/tick", _form_for(page, "pack:0"))

    # undo puts the tick back exactly
    assert "Undone: the tick is back as it was." in post("/travel/undo", {"action_id": action_id, "trip": "trip-c"})
    assert core.edits.get("trip-c", domain="travel").record.fields["route_checked"] == "no"
    assert "Route: not checked" in get("/travel?trip=trip-c")

    # a packing item is ticked by its line; the list keeps its other rows
    page = get("/travel?trip=trip-c")
    assert "Tick coat" in page
    assert "Ticked: coat" in post("/travel/tick", _form_for(page, "pack:1"))
    assert core.edits.get("trip-c", domain="travel").record.fields["packing_checklist"] == "0\tDocuments\tpass\n1\tcoat"
    assert "Packing: 1 of 2 packed." in get("/travel?trip=trip-c")
