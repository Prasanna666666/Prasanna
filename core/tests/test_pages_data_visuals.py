"""PAGE-01 / PAGE-02 data visuals: the Travel trip cards, the Documents visuals and the Photos visuals, from the Core's own data. Synthetic data only.

A visual shows only what its granted source holds: an ungranted source (its port refused) shows nothing, and an empty index gives no visual.
"""

from __future__ import annotations

from conftest import World, grant
from test_insights import _docs, _Consent
from test_pages import _owner, _page

from atlas_core import pages
from atlas_core.api import CoreError
from atlas_core.app import _travel_trip_rows

LISBON = {"id": "trip-lisbon", "title": "Lisbon week", "starts": "2027-03-10", "destination": "Lisbon", "journey_status": "planned"}
DONE = {"id": "trip-porto", "title": "Porto", "starts": "2026-01-02", "destination": "Porto", "journey_status": "done"}


def _visual(body: dict, title: str) -> dict:
    return next(v for v in body["visuals"] if v["title"] == title)


def _photos(latest: list[dict], places: list[dict] | None = None) -> dict:
    months = [{"month": "2026-12", "photos": len(latest), "videos": 0}] if latest else []  # an empty index has no months
    return {"state": "metadata_snapshot", "total_in_snapshot": len(latest), "input_capped": False, "months": months, "latest": latest, "places": places or []}


# -- Travel: the trip records as trip cards ----------------------------------------------------------------------------------------------


def test_a_synthetic_trip_shows_on_the_travel_page(tmp_path):
    h = _owner(tmp_path, ["travel"])
    h.api._trip_records_port = lambda: [LISBON, DONE]
    status, body = _page(h, "travel")
    assert status == 200 and body["status"] == "ok"
    trips = _visual(body, "Trips")
    assert trips["kind"] == "list" and trips["items"] == [{"label": "Lisbon week", "value": "Lisbon · 2027-03-10"}]  # the done trip is not listed


def test_trip_weather_is_added_to_the_trip_card_where_present(tmp_path):
    h = _owner(tmp_path, ["travel"])
    h.api._trip_records_port = lambda: [LISBON]
    h.api._trip_weather_port = lambda: [{"trip": "trip-lisbon", "title": "Lisbon week", "destination": "Lisbon", "days_until": 70, "temperature_c": 14.0, "condition": "clear"}]
    _, body = _page(h, "travel")
    assert _visual(body, "Trips")["items"][0]["value"] == "Lisbon · 2027-03-10 · 14.0 C, clear"


def test_the_builder_lists_planned_trips_nearest_first_without_a_destination(tmp_path):
    rows = [
        {"id": "b", "title": "", "starts": "2027-06-01", "destination": "Rome", "journey_status": "planned"},
        {"id": "a", "title": "Lisbon week", "starts": "2027-03-10", "destination": "Lisbon", "journey_status": "planned"},
        {"id": "c", "title": "No place yet", "starts": "2027-04-01", "destination": "", "journey_status": "planned"},
    ]
    body = pages.build("travel", {"trip_records": rows}, [])
    assert [item["label"] for item in _visual(body, "Trips")["items"]] == ["Lisbon week", "Rome"]


def test_no_travel_grant_shows_no_trip(tmp_path):
    h = _owner(tmp_path, ["travel"])

    def refused() -> list[dict]:
        raise CoreError("source_denied")

    h.api._trip_records_port = refused
    status, body = _page(h, "travel")
    assert status == 200 and body["status"] == "no_source" and body["visuals"] == []


def test_the_trip_rows_are_empty_without_the_travel_grant():
    class _Edits:
        def in_domain(self, domain: str):
            raise AssertionError("no trip record is read without the Travel grant")

    class _Access:
        def grant_id(self, source: str):
            return None

    assert _travel_trip_rows(_Edits(), _Access()) == []


# -- Documents: the indexed documents by type and newest ---------------------------------------------------------------------------------


def test_a_synthetic_indexed_document_shows_on_the_documents_page(tmp_path):
    h = _owner(tmp_path, ["documents"])
    h.api._consent = _Consent(_docs("synthetic plan.pdf", "synthetic notes.txt"))
    status, body = _page(h, "documents")
    assert status == 200 and body["status"] == "ok"
    newest = _visual(body, "Documents")
    assert {"label": "synthetic plan.pdf", "value": "2026-12-01"} in newest["items"]
    by_type = _visual(body, pages.DOCUMENTS_TYPE_TITLE)
    assert {"label": "PDF", "value": "1 document"} in by_type["items"] and {"label": "TXT", "value": "1 document"} in by_type["items"]


def test_an_empty_document_index_gives_no_visual_and_no_button(tmp_path):
    h = _owner(tmp_path, ["documents"])
    h.api._consent = _Consent([])
    status, body = _page(h, "documents")
    assert status == 200 and body["status"] == "ok" and body["visuals"] == []


def test_an_ungranted_document_source_shows_nothing(tmp_path):
    h = _owner(tmp_path, [])

    class _Refused(_Consent):
        def list_documents(self):
            raise CoreError("source_denied")

    h.api._consent = _Refused(_docs("synthetic plan.pdf"))
    status, body = _page(h, "documents")
    assert status == 200 and body["status"] == "no_source" and body["visuals"] == []


# -- Photos: the indexed photos by place and by recent date ------------------------------------------------------------------------------


def test_a_synthetic_photo_with_a_place_shows_on_the_photos_page(tmp_path):
    h = _owner(tmp_path, ["photos"])
    latest = [
        {"id": "p1", "taken_at": "2026-12-20T10:00:00Z", "kind": "photo"},
        {"id": "p2", "taken_at": "2026-12-20T11:00:00Z", "kind": "photo"},
        {"id": "p3", "taken_at": "2026-12-18T09:00:00Z", "kind": "photo"},
    ]
    places = [{"label": "Lisbon", "photos": 2, "named_by": "index"}]
    h.api._photo_timeline_port = lambda filters: _photos(latest, places)
    status, body = _page(h, "photos")
    assert status == 200 and body["status"] == "ok"
    assert _visual(body, pages.PHOTO_PLACE_TITLE)["items"] == [{"label": "Lisbon", "value": "2 photos"}]
    assert _visual(body, pages.PHOTO_DATE_TITLE)["items"] == [
        {"label": "2026-12-20", "value": "2 photos"},
        {"label": "2026-12-18", "value": "1 photos"},
    ]
    assert all(item["visual"] != "places_and_events" for item in body["missing"])


def test_photos_without_place_names_show_the_dates_and_name_the_places_as_missing(tmp_path):
    h = _owner(tmp_path, ["photos"])
    h.api._photo_timeline_port = lambda filters: _photos([{"id": "p1", "taken_at": "2026-12-20T10:00:00Z", "kind": "photo"}])
    _, body = _page(h, "photos")
    assert all(v["title"] != pages.PHOTO_PLACE_TITLE for v in body["visuals"])
    assert [item["visual"] for item in body["missing"]] == ["places_and_events"]


def test_an_empty_photo_index_gives_no_visual_and_no_button(tmp_path):
    h = _owner(tmp_path, ["photos"])
    h.api._photo_timeline_port = lambda filters: _photos([])
    status, body = _page(h, "photos")
    assert status == 200 and body["visuals"] == []


def test_an_ungranted_photo_source_shows_nothing(tmp_path):
    h = _owner(tmp_path, [])

    def refused(filters: dict) -> dict:
        raise CoreError("source_denied")

    h.api._photo_timeline_port = refused
    status, body = _page(h, "photos")
    assert status == 200 and body["status"] == "no_source" and body["visuals"] == []


def test_no_grant_at_all_shows_no_data_visual_on_any_data_page(tmp_path):
    h = _owner(tmp_path, [])
    h.api._consent = None  # no document index is reachable without the Documents grant
    for page in ("travel", "documents", "photos"):
        _, body = _page(h, page)
        assert body["status"] == "no_source" and body["visuals"] == [], page
