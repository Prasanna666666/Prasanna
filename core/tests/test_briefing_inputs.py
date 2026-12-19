"""Portable owner-only priority Mail and opt-in connected weather/travel inputs."""

from datetime import UTC, datetime, timedelta

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets
from atlas_core.mail import InMemoryMailbox

NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)
SCHEDULE = "/v1/briefing/schedule"
PRIORITY = "/v1/briefing/priority-mail"
LINK = {"fields": {"address": "https://example.invalid", "token": "synthetic"}}


class StatusBridge:
    def __init__(self, value):
        self.value = value
        self.reads = []

    def check(self, _credentials):
        return "ok"

    def read(self, scope, _credentials):
        self.reads.append(scope)
        return self.value

    def act(self, *_):
        raise AssertionError("a briefing is read-only")


def _connect_world(tmp_path):
    weather = StatusBridge(
        {
            "observed_at": NOW.isoformat(),
            "area": "Eindhoven fixtures",
            "temperature_tenths_c": -37,
            "condition": "fog",
        }
    )
    travel = StatusBridge({"updates": [{"id": "test-trip", "title": "Synthetic train", "status": "delayed", "observed_at": NOW.isoformat()}]})
    world = OpsWorld(tmp_path, timezone=UTC, secrets=MemorySecrets(), connector_adapters={"weather": weather, "travel": travel})
    world.clock.now = NOW
    return world, weather, travel


def test_status_bridges_are_never_read_by_legacy_defaults_and_run_only_after_explicit_section_choice(tmp_path):
    world, weather, travel = _connect_world(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        call("POST", "/v1/connectors/weather/connect", LINK)
        call("POST", "/v1/connectors/travel/connect", LINK)
        call("POST", SCHEDULE, {"schedule": {"cadence": "daily", "hour": 18, "minute": 30}})
        world.clock.advance(1800)
        core.briefing.tick()
        assert weather.reads == [] and travel.reads == []
        call("POST", SCHEDULE, {"schedule": {"cadence": "daily", "hour": 18, "minute": 30, "areas": ["connected_weather", "connected_travel_updates"]}})
        assert weather.reads == [] and travel.reads == []
        world.clock.advance(86_400)
        for report in (weather.value, travel.value["updates"][0]):
            report["observed_at"] = world.clock().isoformat()
        core.briefing.tick()
        brief = call("GET", "/v1/briefing")["latest"]
        entries = {row["area"]: row["items"] for row in brief["sections"]}
        assert "-3.7 °C" in entries["connected_weather"][0]["title"]
        assert entries["connected_travel_updates"][0]["title"] == "Delayed: Synthetic train"
        assert set(weather.reads) == {"forecast"} and set(travel.reads) == {"status_updates"}
        journal = (tmp_path / "core" / "briefing.json").read_text()
        assert "Synthetic train" not in journal and "Eindhoven fixtures" not in journal and "test-trip" not in journal
        call("POST", "/v1/connectors/travel/disconnect", {})
        reads = len(travel.reads)
        assert call("GET", "/v1/briefing")["latest"]["sections"][1]["items"] == []
        assert len(travel.reads) == reads
        weather.value["observed_at"] = (world.clock() - timedelta(hours=12)).isoformat()
        unavailable = call("GET", "/v1/briefing")["latest"]["sections"][0]
        assert unavailable["reason"] == "unconfirmed" and unavailable["items"] == []
    finally:
        world.close()


def test_priority_mail_includes_only_its_exact_marked_subject_and_rechecks_grant(tmp_path):
    mailbox = InMemoryMailbox(
        [
            {
                "message_id": "marked-test",
                "sender": "owner@example.invalid",
                "subject": "June change",
                "date": NOW.isoformat(),
                "body": "Private body should not leave the Mail index in this workflow.",
            },
            {
                "message_id": "other-test",
                "sender": "other@example.invalid",
                "subject": "Unmarked sender",
                "date": NOW.isoformat(),
                "body": "Unmarked item must not be used.",
            },
        ]
    )
    world = OpsWorld(tmp_path, timezone=UTC, mailbox=("mail", mailbox))
    world.clock.now = NOW
    try:
        core = world.build()
        call = _api(world, core)
        query = {"query": "June change", "scope": ["mail"]}
        world.enable(core, "mail")
        core.indexes["mail"].scan()
        while core.indexes["mail"].run(10)["pending"]:
            pass
        match = call("POST", "/v1/library/search", query)["results"][0]["source_id"]
        assert call("POST", PRIORITY, {"source_id": match, "include": True}, status=401, signed=False)["code"] == "unauthenticated"
        assert call("POST", PRIORITY, {"source_id": match, "include": True}) == {"included": True}
        call("POST", SCHEDULE, {"schedule": {"cadence": "daily", "hour": 18, "minute": 30, "areas": ["priority_mail"]}})
        world.clock.advance(1800)
        core.briefing.tick()
        brief = call("GET", "/v1/briefing")["latest"]
        [section] = brief["sections"]
        [item] = section["items"]
        assert item["title"] == "June change" and item["kind"] == "priority_message"
        assert "Private body" not in repr(brief) and "Unmarked sender" not in repr(brief)
        assert "June change" not in (tmp_path / "core" / "briefing.json").read_text()
        grant = next(row["grant_id"] for row in call("GET", "/v1/consent")["grants"] if row["source_type"] == "mail")
        call("DELETE", f"/v1/consent/{grant}")
        reads = mailbox.reads
        unavailable = call("GET", "/v1/briefing")["latest"]["sections"][0]
        assert unavailable["items"] == [] and unavailable["state"] == "not_permitted" and mailbox.reads == reads
    finally:
        world.close()


def test_priority_mail_mark_rolls_back_if_owner_is_revoked_after_the_mark_is_staged(tmp_path, monkeypatch):
    mailbox = InMemoryMailbox(
        [
            {"message_id": "marked-test", "sender": "owner@example.invalid", "subject": "June change", "date": NOW.isoformat(), "body": "Synthetic text."},
        ]
    )
    world = OpsWorld(tmp_path, timezone=UTC, mailbox=("mail", mailbox))
    world.clock.now = NOW
    try:
        core = world.build()
        own = _api(world, core)
        world.enable(core, "mail")
        index = core.indexes["mail"]
        assert index.scan()
        while index.run(20)["pending"]:
            pass
        match = own("POST", "/v1/library/search", {"query": "June change", "scope": ["mail"]})["results"][0]["source_id"]
        grant = core.access.grant_id("mail")
        assert grant is not None
        original = core.edits.change_briefing_mail_mark

        def revoke_after_stage(*args, before_commit):
            def lose_access():
                world.clients.revoke("client-mac-0001")
                before_commit()

            return original(*args, before_commit=lose_access)

        monkeypatch.setattr(core.edits, "change_briefing_mail_mark", revoke_after_stage)
        assert own("POST", PRIORITY, {"source_id": match, "include": True}, status=403)["code"] == "forbidden"
        assert core.edits.briefing_mail_marks(grant, NOW.isoformat()) == []
    finally:
        world.close()
