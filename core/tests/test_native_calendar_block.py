from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from conftest import KEY
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.actions import ActionGateway, AuditFile
from atlas_core.native_calendar_block import CalendarTarget, NativeCalendarBlocks
from atlas_core.records import InMemoryRecords


class LocalOnly:
    def __init__(self):
        self.events = {}
        self.calls = []
        self.after_read = lambda: None

    def targets(self):
        return [CalendarTarget("local-id", "On this Mac", True), CalendarTarget("cloud-id", "Shared", False)]

    def create(self, block, *, current):
        assert current() and block.calendar == "local-id"
        identity = f"event-{len(self.calls) + 1}"
        self.calls.append(("new", identity))
        self.events[identity] = replace(block, revision="version-one")
        return identity

    def read(self, identity):
        self.after_read()
        return self.events.get(identity)

    def remove(self, identity, expected, *, current):
        if not current() or self.events.get(identity) != expected:
            return False
        self.calls.append(("undo", identity))
        del self.events[identity]
        return True


def _payload(grant, calendar="local-id"):
    return {"calendar": calendar, "title": "Private focus", "starts": "2026-12-19T13:00:00+01:00", "ends": "2026-12-19T13:30:00+01:00", "grant": grant}


def test_calendar_target_does_not_expose_clouds_and_action_never_replaces_external_edit(tmp_path):
    native = LocalOnly()
    world = OpsWorld(tmp_path, native_calendar=native, records={"calendar": (InMemoryRecords("calendar", []), KEY + "c")})
    core = world.build()
    try:
        call = _api(world, core)
        route = "/v1/calendar/local-targets"
        call("GET", route, status=403)
        world.enable(core, "calendar")
        current = call("GET", route)
        assert current["calendars"] == [{"id": "local-id", "label": "On this Mac"}]
        grant = current["grant"]

        def create(payload, key):
            return call("POST", "/v1/actions", {"action": "calendar.create_native_block", "payload": payload, "idempotency_key": key})

        refused = create(_payload(grant, calendar="cloud-id"), "create-cloud-one")
        assert refused["status"] != "done" and native.calls == []
        created = create(_payload(grant), "local-native-once")
        assert created["status"] == "done" and native.calls == [("new", "event-1")]
        assert native.events["event-1"].start == datetime(2026, 12, 19, 12, tzinfo=UTC)
        assert create(_payload(grant), "local-native-once")["result"] == created["result"]
        native.events["event-1"] = replace(native.events["event-1"], revision="changed-externally")
        undone = call("POST", "/v1/actions/undo", {"action_id": created["action_id"]})
        assert undone["status"] == "refused" and "event-1" in native.events
        fresh = create(_payload(grant), "local-native-followup")
        assert call("POST", "/v1/actions/undo", {"action_id": fresh["action_id"]})["status"] == "done"
        assert native.calls[-1] == ("undo", "event-2")
    finally:
        world.close()


def test_source_generation_change_before_undo_keeps_the_native_record(tmp_path):
    native = LocalOnly()
    active = "initial-grant"
    port = NativeCalendarBlocks(native, lambda: active)
    actions = ActionGateway(lambda: datetime.now(UTC), AuditFile(tmp_path / "synthetic-audit.jsonl"), [])
    port.install(actions)
    done = actions.propose("calendar.create_native_block", _payload(active), origin="owner_request", idempotency_key="native-block-1")
    assert done.status == "done"
    active = "new-grant"
    assert actions.undo(done.action_id).code == "undo_conflict"
    assert native.calls == [("new", "event-1")]


@pytest.mark.parametrize("changes", [{"organizer": "ignored"}, {"title": "bad\nline"}, {"starts": "2026-12-19T12:00:00"}])
def test_native_calendar_action_rejects_external_or_ambiguous_payload_before_writes(tmp_path, changes):
    native = LocalOnly()
    actions = ActionGateway(lambda: datetime.now(UTC), AuditFile(tmp_path / "synthetic-audit.jsonl"), [])
    NativeCalendarBlocks(native, lambda: "grant").install(actions)
    result = actions.propose("calendar.create_native_block", _payload("grant") | changes, origin="owner_request", idempotency_key="native-refuse-1")
    assert result.status != "done" and native.calls == []


def test_eventkit_adapter_never_materializes_cloud_or_alarm_and_rereads_before_removal():  # noqa: C901 - synthetic EventKit adapter fixture
    from types import SimpleNamespace

    from atlas_core.actions import ActionNotPerformed
    from atlas_core.native_calendar_block import CalendarBlock, EventKitLocalCalendar

    class Target:
        def __init__(self, identity, kind, mask):
            self.identity, self.kind, self.mask = identity, kind, mask

        def calendarIdentifier(self):
            return self.identity

        def title(self):
            return self.identity

        def source(self):
            return SimpleNamespace(sourceType=lambda: self.kind)

        def allowsContentModifications(self):
            return True

        def supportedEventAvailabilities(self):
            return self.mask

    local, cloud, busy = Target("local", 0, 4), Target("cloud", 1, 4), Target("busy-only", 0, 2)
    events = {}
    api_calls = []

    class Event:
        def __init__(self):
            self.data = {"eventIdentifier": "native-1", "lastModifiedDate": dates(12000)}

        def __getattr__(self, name):
            if name.startswith("set") and name.endswith("_"):
                key = name[3].lower() + name[4:-1]

                def assign(value):
                    self.data[key] = value

                return assign
            return lambda: self.data.get(name)

    class Store:
        def calendarsForEntityType_(self, entity):
            assert entity == 0
            return [local, cloud, busy]

        def calendarWithIdentifier_(self, key):
            return {t.identity: t for t in (local, cloud, busy)}.get(key)

        def predicateForEventsWithStartDate_endDate_calendars_(self, start, end, calendars):
            assert calendars == [local]
            return start, end

        def eventsMatchingPredicate_(self, interval):
            assert interval[0].timeIntervalSince1970() < interval[1].timeIntervalSince1970()
            return list(events.values())

        def eventWithIdentifier_(self, key):
            return events.get(key)

        def saveEvent_span_error_(self, event, span, expected):
            assert span == 0 and expected is None and event.calendar() is local
            assert event.availability() == 1 and event.alarms() == []
            api_calls.append("saved")
            events[event.eventIdentifier()] = event
            return True, None

        def removeEvent_span_error_(self, event, span, expected):
            assert span == 0 and expected is None and event.calendar() is local
            api_calls.append("removed")
            del events[event.eventIdentifier()]
            return True, None

        def reset(self):
            api_calls.append("reset")

    def dates(seconds):
        return SimpleNamespace(timeIntervalSince1970=lambda: seconds)

    fake = SimpleNamespace(
        EKSourceTypeLocal=0,
        EKEntityTypeEvent=0,
        EKCalendarEventAvailabilityFree=4,
        EKEventAvailabilityFree=1,
        EKSpanThisEvent=0,
        EKEventStore=SimpleNamespace(alloc=lambda: SimpleNamespace(init=Store)),
        EKEvent=SimpleNamespace(eventWithEventStore_=lambda _: Event()),
    )
    adapter = EventKitLocalCalendar(fake, lambda: True, dates)
    assert adapter.targets() == [CalendarTarget("local", "local", True)]
    block = CalendarBlock("local", "One private event", datetime.fromtimestamp(18000, UTC), datetime.fromtimestamp(18600, UTC))
    with pytest.raises(OSError, match="calendar_not_permitted"):
        adapter.create(replace(block, calendar="cloud"), current=lambda: True)
    identity = adapter.create(block, current=lambda: True)
    current = adapter.read(identity)
    assert current.values() == block.values()
    with pytest.raises(ActionNotPerformed, match="calendar_block_already_exists"):
        adapter.create(block, current=lambda: True)  # user retries with a new action after a lost response
    assert api_calls == ["saved"] and len(events) == 1
    assert not adapter.remove(identity, current, current=lambda: False)
    events[identity].data["notes"] = "an edit"
    assert not adapter.remove(identity, current, current=lambda: True)
    assert api_calls == ["saved"]
    events[identity].data.pop("notes")
    assert adapter.remove(identity, current, current=lambda: True) and adapter.read(identity) is None
    assert api_calls == ["saved", "removed", "reset"]
