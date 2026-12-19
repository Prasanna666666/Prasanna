import json
from datetime import UTC, datetime

import pytest
from conftest import World
from test_api import Harness

from atlas_core.sports_schedule import ScheduleError, preview

NOW = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
PATH = "/v1/interests/sports-schedule/preview"
FIXTURE = {
    "id": "example-1",
    "sport": "field_hockey",
    "title": "India vs Netherlands",
    "competition": "Sample fixtures",
    "status": "scheduled",
    "starts": "2027-06-22T20:00:00+02:00",
    "zone": "Europe/Amsterdam",
    "venue": "Sample venue",
    "source": "https://example.invalid/fixture",
}


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, [])
    w.clock.now = NOW
    return w


def document(*rows, checked="2026-12-01T13:00:00Z"):
    return {"version": 1, "checked_at": checked, "fixtures": list(rows)}


def test_explicit_offsets_and_supplier_status_are_kept_without_inferring_results():
    past = {**FIXTURE, "id": "before", "starts": "2026-06-22T20:00:00+02:00"}
    postponed = {**FIXTURE, "id": "later", "status": "postponed", "starts": None, "zone": None}
    data = preview(json.dumps(document(postponed, FIXTURE, past)).encode(), NOW)
    assert data["basis"] == "supplied_snapshot"
    assert [row["id"] for row in data["fixtures"]] == ["before", "example-1", "later"]
    assert data["fixtures"][0]["past_start"] is True and data["fixtures"][0]["status"] == "scheduled"
    assert data["fixtures"][1]["starts"] == "2027-06-22T20:00:00+02:00"


@pytest.mark.parametrize(
    "change",
    [
        {"starts": "2027-06-22T20:00:00+01:00"},
        {"starts": "2027-06-22T20:00:00-00:00"},
        {"starts": None},
        {"source": "http://example.invalid"},
        {"source": "https://evil@official.example/fixture"},
        {"source": "https://example.invalid/fixture?credential=private"},
        {"source": "https://127.0.0.1/a"},
    ],
)
def test_fixture_rejects_unknown_offset_unaligned_zone_and_untrusted_source_shapes(change):
    with pytest.raises(ScheduleError):
        preview(json.dumps(document({**FIXTURE, **change})).encode(), NOW)


def test_fixture_refuses_duplicate_or_future_snapshot():
    with pytest.raises(ScheduleError):
        preview(json.dumps(document(FIXTURE, FIXTURE)).encode(), NOW)
    with pytest.raises(ScheduleError):
        preview(json.dumps(document(FIXTURE, checked="2026-12-18T13:00:00Z")).encode(), NOW)


def test_schedule_is_a_signed_owner_preview_without_network_or_persistence(world):
    harness = Harness(world)
    body = document(FIXTURE, checked="2025-01-01T13:00:00Z")
    assert harness.json("POST", PATH, body, version="1.1", sign=False)[0] == 401
    assert Harness(world, owner=False).json("POST", PATH, body, version="1.1")[0] == 403
    status, page = harness.json("POST", PATH, body, version="1.1")
    assert status == 200 and page["fixtures"][0]["sport"] == "field_hockey"
    assert "India vs Netherlands" not in repr(world.lines)
    assert world.store.conversations() == []
