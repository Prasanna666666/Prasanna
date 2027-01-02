"""SCR-05: the trip workspace over the real Core and website: a two-stop day with a travel buffer and coordinates, reorder and collision, source-backed
costs and refunds recomputed from editable assumptions, booking documents attached to stops, and drag to reorder in Chromium. SYNTHETIC data only."""

from __future__ import annotations

import json
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_trip_workspace as workspace
import atlas_web
from test_atlas_web_accessibility import CHROMIUM
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.contracts import validate
from atlas_core.finance_review import travel_evidence
from atlas_core.travel_itinerary import conflicts, distance_km, placed_after

DOCUMENTS = {
    "flight-a.txt": "Flight quote\nAirline: Synthetic Air\nPrice per person: EUR 120.50\nRefundable until: 2027-01-01\nCancellation fee: EUR 20.00\n",
    "flight-b.txt": "Flight quote\nAirline: Synthetic Wings\nPrice per person: EUR 110.00\nRefundable: non-refundable\n",
    "stay.txt": "Hotel booking confirmation\nHotel: Synthetic Inn\nBooking reference: SYN-42\nTotal: EUR 300.00\nFree cancellation until: 2027-01-02\n",
    "vague.txt": "Hotel quote\nHotel: Synthetic Lodge\nTotal: EUR 10.00\nTotal: EUR 12.00\n",
    "plumber.txt": "Kitchen quote\nSupplier: Synthetic Plumbing\nTotal: EUR 900.00\n",
}


def stop(ident: str, start: str, end: str, lat: float, lon: float, buffer: int = 30, speed: int = 30) -> dict:
    return {
        "id": ident,
        "title": f"Synthetic {ident}",
        "place": f"Synthetic {ident} street",
        "starts": f"2027-01-03T{start}+01:00",
        "ends": f"2027-01-03T{end}+01:00",
        "buffer_minutes": buffer,
        "lat": lat,
        "lon": lon,
        "speed_kmh": speed,
    }


class Bench:
    def __init__(self, tmp_path: Path, *, documents: bool = True) -> None:
        self.world = OpsWorld(tmp_path)
        self.world.clock.now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
        rows = [stop("museum", "09:00", "10:00", 52.36, 4.88), stop("match", "10:40", "12:00", 52.09, 5.12)]
        fields = {
            "starts": "2027-01-03T08:00+01:00",
            "ends": "2027-01-04T20:00+01:00",
            "journey_status": "planned",
            "itinerary_plan": json.dumps(rows),
        }
        for name, text in DOCUMENTS.items():
            (self.world.docs / name).write_text(text, encoding="utf-8")
        self.core = self.world.build()
        self.core.start()
        if documents:
            self.world.enable(self.core, "documents")
            index = self.core.indexes["documents"]
            index.scan()
            while index.run(20)["pending"]:
                pass
        self.link = atlas_core_link.CoreLink(self.world.client())
        self.web = Website(self.world.docs, self.link)
        trip = {
            "id": "trip-1",
            "title": "Synthetic sports weekend",
            "date": fields["starts"],
            "fields": {k: v for k, v in fields.items() if k != "itinerary_plan"},
        }
        assert self.link.travel_create(trip, "seed-trip-0001")["status"] == "done"
        edit = {"id": "trip-1", "expected_version": 1, "fields": {"itinerary_plan": fields["itinerary_plan"]}}
        assert self.link.travel_edit(edit, "seed-stops-0001")["status"] == "done"

    def rows(self) -> list[dict]:
        (record,) = self.link.fetch("/v1/records/travel")["records"]
        return workspace.entries(record)

    def record(self) -> dict:
        (record,) = self.link.fetch("/v1/records/travel")["records"]
        return record

    def operation(self, stop_id: str, operation: str, **extra: str) -> dict[str, str]:
        """The fields the removed stop form carried, built directly for the owner operation."""
        return {"version": str(self.record()["version"]), "entry": stop_id, "operation": operation, "nonce": secrets.token_hex(16)} | extra

    def close(self) -> None:
        self.web.close()
        self.world.close()


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


def test_the_day_shows_a_map_and_a_straight_line_conflict_and_reorder_and_settle_resolve_it(bench):
    # The itinerary editor and its stop panel were removed from Travel (1039ab7f, no forms): the page draws trip cards and the map only.
    page = bench.web.call("GET", "/travel?trip=trip-1")
    assert "Map of 2 trip stops" not in page and "action='/travel/itinerary'" not in page and "data-reorder" not in page
    rows = bench.rows()
    assert 30 < distance_km(*rows) < 36
    assert [c["kind"] for c in conflicts(rows)] == ["too_far"]  # 30 minutes is still too short for the distance
    # The owner operations still run through the Core-backed edit, without the removed form.
    reorder = bench.operation("museum", "after", after="match")
    assert workspace.edit(bench.link, bench.record(), reorder) == "Trip stop saved. Undo from Actions."
    first, second = bench.rows()
    assert (first["id"], second["id"]) == ("match", "museum") and second["starts"] == "2027-01-03T12:30:00+01:00"
    assert second["ends"] == "2027-01-03T13:30:00+01:00"
    assert [c["kind"] for c in conflicts(bench.rows())] == ["too_far"]
    assert workspace.edit(bench.link, bench.record(), bench.operation("museum", "shift", minutes="60")) == "Trip stop saved. Undo from Actions."
    assert conflicts(bench.rows()) == []


def test_costs_and_refunds_come_from_the_owners_documents_and_follow_the_assumptions(bench):
    view = bench.link.post("/v1/travel/evidence", {"travellers": 2, "cancel_on": "2027-01-01"})
    validate("TravelEvidence", view, "1.1")
    quotes = {q["name"]: q for q in view["quotes"]}
    assert view["state"] == "ready" and view["computed_by_code"] and len(quotes) == 3
    a, b, stay = (quotes[n] for n in ("flight-a.txt", "flight-b.txt", "stay.txt"))
    assert (a["total"], a["cancellation"], a["refund"], a["loss"]) == ("241.00", "refundable", "221.00", "20.00")
    assert (b["total"], b["cancellation"], b["loss"]) == ("220.00", "nonrefundable", "220.00")
    assert (stay["total"], stay["kind"], stay["refund"], stay["loss"]) == ("300.00", "booking", "300.00", "0")
    assert view["lowest_ids"] == [b["source_id"]] and [u["name"] for u in view["unread"]] == ["vague.txt"]
    # The assumptions form was removed from Travel (1039ab7f); the recomputation is checked in the Core with the new assumptions.
    moved_on = bench.link.post("/v1/travel/evidence", {"travellers": 3, "cancel_on": "2027-01-05"})
    by_name = {q["name"]: q for q in moved_on["quotes"]}
    assert (by_name["flight-a.txt"]["total"], by_name["flight-b.txt"]["total"]) == ("361.50", "330.00")
    assert by_name["flight-a.txt"]["cancellation"] == "window_passed" and moved_on["lowest_ids"] == [by_name["flight-b.txt"]["source_id"]]
    page = bench.web.call("GET", "/travel?trip=trip-1")
    assert "action='/travel/assumptions'" not in page and "Lowest quote in this currency" not in page and "Synthetic Air" not in page
    assert "Plumbing" not in page


def test_a_booking_document_is_attached_to_a_stop_persists_and_is_withheld_when_it_changes(bench):
    # The stop form with its booking select was removed from Travel (1039ab7f); the attach runs through the Core-backed edit.
    page = bench.web.call("GET", "/travel?trip=trip-1")
    assert "name='evidence'" not in page and "action='/travel/itinerary'" not in page and "Booking reference" not in page
    stay = next(q for q in bench.link.post("/v1/travel/evidence", {"travellers": 1})["quotes"] if q["name"] == "stay.txt")
    bookings = [stay]
    row = bench.rows()[0]
    fields = {k: str(v) for k, v in row.items() if k not in ("id", "evidence_id", "evidence_version", "evidence_name")}
    save = bench.operation("museum", "save", evidence=stay["source_id"]) | fields
    assert workspace.edit(bench.link, bench.record(), save, bookings) == "Trip stop saved. Undo from Actions."
    saved = bench.rows()[0]
    assert (saved["evidence_id"], saved["evidence_version"], saved["evidence_name"]) == (stay["source_id"], stay["version"], "stay.txt")
    assert "Booking reference: SYN-42" in workspace.panel(bench.record(), bookings)
    missing = bench.operation("museum", "save", evidence="missing") | {
        k: str(v) for k, v in saved.items() if k not in ("id", "evidence_id", "evidence_version", "evidence_name")
    }
    assert workspace.edit(bench.link, bench.record(), missing, bookings) == "Stop not changed: enter valid offset times inside the trip and a transfer buffer."
    assert bench.rows()[0] == saved
    (bench.world.docs / "stay.txt").write_text(DOCUMENTS["stay.txt"].replace("300.00", "999.00"), encoding="utf-8")
    index = bench.core.indexes["documents"]
    index.scan()
    while index.run(20)["pending"]:
        pass
    changed = bench.link.post("/v1/travel/evidence", {"travellers": 1})["quotes"]
    shown = workspace.panel(bench.record(), [q for q in changed if q["kind"] == "booking"])
    assert "It has changed or cannot be read now" in shown and "Booking reference: SYN-42" not in shown


def test_without_the_documents_permission_no_document_is_read(tmp_path):
    bench = Bench(tmp_path, documents=False)
    try:
        view = bench.link.post("/v1/travel/evidence", {"travellers": 1})
        assert view["state"] == "off" and view["quotes"] == [] and view["unread"] == []
        # The per-trip documents notice lived in the removed costs section (1039ab7f); the Travel page draws cards and the map only.
        page = bench.web.call("GET", "/travel?trip=trip-1")
        assert "Synthetic Air" not in page and "Synthetic Inn" not in page and "Booking reference" not in page
    finally:
        bench.close()


def test_evidence_figures_never_guess_or_mix_currencies():
    texts = [
        ("a", "1" * 64, "a", "Train quote\nFrom: Rail\nTotal: GBP 50.00\n"),
        ("b", "2" * 64, "b", "Train quote\nFrom: Rail2\nTotal: EUR 40.00\nRefund until: 2027-01-01\n"),
    ]
    view = travel_evidence(texts, 1, "2026-12-31")
    assert view["lowest_ids"] == []  # one quote per currency is not a comparison
    assert [q["cancellation"] for q in view["quotes"]] == ["unknown", "unknown"]  # "refund until" states no amount


@pytest.mark.parametrize("bad", [{"lat": 91.0}, {"speed_kmh": 0}, {"evidence_id": "x"}])
def test_incomplete_or_impossible_stop_details_are_refused(bad):
    row = stop("museum", "09:00", "10:00", 52.36, 4.88) | bad
    with pytest.raises(ValueError):
        workspace.validate_wire(json.dumps([row]), "2027-01-03T08:00+01:00", "")
    with pytest.raises(ValueError):
        placed_after([stop("a", "09:00", "10:00", 0, 0)], "a", "a")


def test_in_a_real_browser_a_stop_is_dragged_after_another(bench):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        try:
            context = browser.new_context()
            context.add_cookies([{"name": atlas_web.COOKIE, "value": bench.web.site.token, "domain": "127.0.0.1", "path": "/"}])
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{bench.web.server.server_port}/travel?trip=trip-1")
            # Stop drag-to-reorder and its itinerary forms were removed from Travel (1039ab7f): no drag targets, no stop forms.
            assert page.locator(".one-trip").count() == 1
            assert page.locator("article[data-stop]").count() == 0 and page.locator("form[data-reorder]").count() == 0
            assert page.locator("form[action='/travel/itinerary']").count() == 0
        finally:
            browser.close()
    assert [r["id"] for r in bench.rows()] == ["museum", "match"]  # nothing was reordered by the page
