"""UC-L25 quiet hours over the signed Core socket: a non-urgent conflict offered at 23:00 is held and absent from the owner's signed
notifications list; after 07:00 the watch round delivers it once; a second watch adds nothing. Synthetic data only; no network."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from test_operations_api import OpsWorld

from atlas_core import contracts

pytestmark = pytest.mark.criterion(5)

NIGHT = datetime(2026, 12, 14, 23, 0, tzinfo=UTC)


@pytest.fixture
def night_world(tmp_path):
    world = OpsWorld(tmp_path, timezone=UTC)
    world.clock.now = NIGHT
    core = world.build()
    core.start()
    yield world, core
    world.close()


def _overlapping_events(owner):
    for rid, start, end in (
        ("qh-a", "2026-12-15T10:00:00+00:00", "2026-12-15T11:00:00+00:00"),
        ("qh-b", "2026-12-15T10:30:00+00:00", "2026-12-15T11:30:00+00:00"),
    ):
        made = owner.act("calendar.create", {"id": rid, "date": start, "title": "Synthetic standup", "fields": {"starts": start, "ends": end}})
        assert made["status"] == "done", made


def test_a_conflict_offered_in_quiet_hours_is_held_off_the_signed_list_and_delivered_once_after_seven(night_world):
    world, core = night_world
    owner = world.client()
    _overlapping_events(owner)

    assert core.watch() == 0  # 23:00 is quiet hours: the conflict is held, not delivered
    held = owner.notifications()
    contracts.validate("NotificationList", held, "1.1")
    assert held["notifications"] == []  # nothing reaches the owner's list during quiet hours

    world.clock.advance(8 * 3600 + 60)  # 07:01: quiet hours are over
    assert core.watch() == 1  # the first round after quiet hours delivers it, once
    listed = owner.notifications()
    contracts.validate("NotificationList", listed, "1.1")
    assert [(n["kind"], n["record_id"], n["state"]) for n in listed["notifications"]] == [("calendar_conflict", "qh-b", "unread")]
    assert "Synthetic standup" not in repr(listed)  # content-free: the title is never kept in the notice

    assert core.watch() == 0  # a second watch round delivers nothing again
    assert core.watch() == 0
    again = owner.notifications()
    assert [(n["kind"], n["record_id"]) for n in again["notifications"]] == [("calendar_conflict", "qh-b")]
