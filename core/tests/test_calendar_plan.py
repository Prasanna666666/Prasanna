"""Normal signed calendar window workflow with synthetic fixtures and checked starts/ends."""

from datetime import UTC, datetime

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.calendar_plan import selection, suggestions
from atlas_core.errors import CoreError
from atlas_core.mail import InMemoryMailbox

NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)
PLAN = {"starts": "2026-12-18T09:00:00+01:00", "ends": "2026-12-18T13:00:00+01:00", "minutes": 60, "apple_calendar": False}
PATH = "/v1/calendar/windows/preview"


def test_rolls_adjacent_and_overlapping_blocks_into_exact_available_windows():
    selected = selection(PLAN, NOW)
    data = suggestions(
        selected,
        [
            ("2026-12-18T09:30:00+01:00", "2026-12-18T10:15:00+01:00"),
            ("2026-12-18T10:10:00+01:00", "2026-12-18T11:00:00+01:00"),
        ],
        None,
    )
    assert data == {
        "state": "ready",
        "basis": "atlas_only",
        "more": False,
        "windows": [
            {"starts": "2026-12-18T10:00:00+00:00", "ends": "2026-12-18T11:00:00+00:00"},
            {"starts": "2026-12-18T11:00:00+00:00", "ends": "2026-12-18T12:00:00+00:00"},
        ],
    }


def test_missing_end_and_unavailable_apple_calendar_never_imply_availability():
    assert suggestions(selection(PLAN, NOW), [("2026-12-18T09:30:00+01:00", None)], None)["windows"] == []
    extra = selection({**PLAN, "apple_calendar": True}, NOW)
    assert suggestions(extra, [], None)["state"] == "incomplete"
    with pytest.raises(CoreError):
        selection({**PLAN, "starts": "2026-12-18T09:00:00"}, NOW)


def test_signed_preview_reads_native_times_only_when_selected_and_current_and_creates_nothing(tmp_path):
    class NativeFixture(InMemoryMailbox):
        requests = 0
        revoke = None

        def busy_snapshot(self, _start, _end):
            self.requests += 1
            if self.revoke is not None:
                self.revoke()
            return [("2026-12-18T10:00:00+01:00", "2026-12-18T11:00:00+01:00")]

    native = NativeFixture()
    world = OpsWorld(tmp_path, records={"calendar": (native, "b" * 64)})
    world.clock.now = NOW
    try:
        core = world.build()
        call = _api(world, core)
        call("POST", PATH, PLAN, signed=False, status=401)
        assert call("POST", PATH, {**PLAN, "apple_calendar": True})["state"] == "incomplete" and native.requests == 0
        world.enable(core, "calendar")
        assert call("POST", PATH, PLAN)["basis"] == "atlas_only" and native.requests == 0
        checked = call("POST", PATH, {**PLAN, "apple_calendar": True})
        assert checked["basis"] == "atlas_and_apple" and len(checked["windows"]) == 3 and native.requests == 1
        assert core.edits is not None and core.edits.in_domain("calendar") == [] and not world.sent
        native.revoke = lambda: core.designation.withdraw("calendar", "calendar-window-grant-revoked")
        guarded = call("POST", PATH, {**PLAN, "apple_calendar": True})
        assert guarded["state"] == "incomplete" and guarded["windows"] == []
    finally:
        world.close()
