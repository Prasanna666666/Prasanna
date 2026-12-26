"""Reviewed travel booking workflow (atlas_core.booking_workflow): refused or unavailable, never a silent booking."""

from datetime import UTC, datetime

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.booking_workflow import BookingWorkflow
from atlas_core.errors import CoreError

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def draft(starts="2027-01-10T09:00:00+00:00", ends="2027-01-10T17:00:00+00:00"):
    return {
        "request_key": "trip-1",
        "calendar": {"title": "Trip to Lisbon", "starts": starts, "ends": ends},
        "offer": {"id": "offer-1"},
    }


def workflow(binding):
    return BookingWorkflow(ActionGateway(clock=lambda: NOW), binding, quote=lambda offer_id: {"status": "unknown"})


def test_a_booking_whose_start_is_already_past_is_refused_as_invalid_request():
    with pytest.raises(CoreError) as refused:
        workflow(lambda: "scope").prepare(draft(starts="2026-12-01T09:00:00+00:00", ends="2026-12-01T17:00:00+00:00"))
    assert refused.value.code == "invalid_request"


def test_without_a_travel_scope_nothing_is_prepared():
    assert workflow(lambda: None).prepare(draft()) == {"status": "unavailable"}


def test_when_the_owner_is_not_active_nothing_is_prepared():
    assert workflow(lambda: "scope").prepare(draft(), owner_active=lambda: False) == {"status": "unavailable"}
