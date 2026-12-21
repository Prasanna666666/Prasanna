"""UC-014 / UC-029 scheduled briefing and UC-038 source watchers: an owner-set time and cadence kept across a restart, one briefing per period, built
from authorised local sources only (attention list, deadlines and events, trips, unusual expenses, changes since the last look) with every figure and
date computed by code; a source that is not permitted is skipped and disclosed; weather and live travel are unavailable and never fetched; notifications
are content-free. Watchers have a visible cadence and daily budget, deduplicate changes (also across a restart), stop before any further read when their
source is revoked, and are listed and paused over signed, owner-only API 1.1 routes. Synthetic data only."""

from __future__ import annotations

import json
import socket
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import KEY
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.briefing import BriefingService, BriefingSources, briefing_id
from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.records import InMemoryRecords, Record
from atlas_core.source_watch import SourceWatchers
from atlas_core.watchers import NotificationCenter

FRIDAY = datetime(2026, 11, 20, 7, 0, tzinfo=UTC)  # a Friday


class Clock:
    def __init__(self, now: datetime = FRIDAY) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def at(self, **kw) -> None:
        self.now = self.now.replace(**kw)

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


class Sources:
    """Synthetic collectors that count their reads, so a test can see what a briefing read."""

    def __init__(self) -> None:
        self.attention_items = [
            {"kind": "calendar_conflict", "record_id": "ev-2", "title": "“Dentist” overlaps “Standup”", "priority": "normal", "key": "conflict:ev-1:ev-2"}
        ]
        self.records = [
            ("notes", "n-tax", "File the tax return", {"due": "2026-11-21T17:00:00+00:00"}),
            ("calendar", "ev-1", "Dentist", {"starts": "2026-11-20T09:00:00+00:00"}),
            ("calendar", "ev-old", "Yesterday", {"starts": "2026-11-19T09:00:00+00:00"}),
            ("calendar", "ev-far", "Far away", {"starts": "2026-12-20T09:00:00+00:00"}),
            ("calendar", "ev-naive", "No offset", {"starts": "2026-11-20T10:00:00"}),
            ("travel", "t-1", "Train to Utrecht", {"departs": "2026-11-21T08:15:00+00:00"}),
        ]
        self.finance_state = "ready"
        self.unusual = [{"record_id": "g9", "day": "2026-11-18", "category": "groceries", "currency": "EUR", "amount": "250.00", "typical": "40.00"}]
        self.reads = {"attention": 0, "records": 0, "finance": 0, "changes": 0}

    def attention(self):
        self.reads["attention"] += 1
        return {"items": list(self.attention_items)}

    def own(self):
        self.reads["records"] += 1
        return list(self.records)

    def finance(self):
        if self.finance_state == "denied":
            return {"state": "denied"}  # what the Finance summary answers without a grant: nothing was read
        self.reads["finance"] += 1
        return {"state": "ready", "unusual": list(self.unusual)}

    def changes(self):
        self.reads["changes"] += 1
        return {"state": "changes", "counts": {"added": 2, "edited": 1, "removed": 0}, "not_checked": ["finance"]}

    def bundle(self) -> BriefingSources:
        return BriefingSources(attention=self.attention, records=self.own, finance=self.finance, changes=self.changes)


def service(tmp_path, clock, sources, offered=None):
    return BriefingService(tmp_path, sources.bundle(), clock, (offered.append if offered is not None else None), tz=UTC)


DAILY = {"schedule": {"cadence": "daily", "hour": 7, "minute": 30}}


# ---- UC-014 / UC-029: the schedule ------------------------------------------------------------------------------------------------------------------
def test_one_briefing_per_period_at_the_owner_set_time_and_the_schedule_and_dedupe_survive_a_restart(tmp_path):
    clock, sources, offered = Clock(), Sources(), []
    first = service(tmp_path, clock, sources, offered)
    view = first.set_schedule(DAILY)
    validate("Briefing", view, "1.1")
    assert view["timezone"] == "UTC"  # UC-L21: the zone the schedule times are read in is shown
    assert view["schedule"] == {"cadence": "daily", "hour": 7, "minute": 30, "weekday": None} and view["next_at"] == "2026-11-20T07:30:00+00:00"
    assert first.tick() is None and offered == []  # 07:00: not yet
    clock.at(minute=30)
    produced = first.tick()
    assert produced == briefing_id("2026-11-20") and first.tick() is None  # once for the day, whatever the number of ticks
    restarted = service(tmp_path, clock, sources, offered)  # a restart: the schedule and the produced period are on disk
    assert restarted.view()["schedule"]["hour"] == 7 and restarted.tick() is None
    clock.advance(hours=5)
    assert restarted.tick() is None
    clock.advance(days=1)
    assert restarted.tick() == briefing_id("2026-11-21")
    assert [(n.kind, n.record_id, n.priority) for n in offered] == [
        ("briefing_ready", produced, "normal"),
        ("briefing_ready", briefing_id("2026-11-21"), "normal"),
    ]
    on_disk = (tmp_path / "briefing.json").read_text()
    for private in ("Dentist", "tax return", "250.00", "groceries", "Utrecht", "40.00", "overlaps"):
        assert private not in on_disk  # content-free at rest: kinds and record ids only


def test_a_time_that_passed_before_the_schedule_was_set_is_not_briefed_and_missed_days_are_not_backfilled(tmp_path):
    clock, sources = Clock(FRIDAY.replace(hour=9)), Sources()
    svc = service(tmp_path, clock, sources)
    svc.set_schedule(DAILY)  # set at 09:00 for 07:30: today's time has passed
    assert svc.tick() is None and svc.view()["next_at"] == "2026-11-21T07:30:00+00:00"
    clock.advance(days=3)  # the Core was off over the weekend: only today's briefing is made, once
    assert svc.tick() == briefing_id("2026-11-23") and svc.tick() is None
    assert len(json.loads((tmp_path / "briefing.json").read_text())["briefings"]) == 1


def test_weekdays_skip_the_weekend_and_a_weekly_briefing_is_made_once_per_week_even_late(tmp_path):
    clock, sources = Clock(FRIDAY.replace(hour=6)), Sources()
    svc = service(tmp_path, clock, sources)
    svc.set_schedule({"schedule": {"cadence": "weekdays", "hour": 7}})
    clock.at(hour=7)
    assert svc.tick() == briefing_id("2026-11-20")
    for _ in range(2):  # Saturday and Sunday
        clock.advance(days=1)
        assert svc.tick() is None
    clock.advance(days=1)
    assert svc.tick() == briefing_id("2026-11-23")  # Monday
    (tmp_path / "w").mkdir()
    weekly = service(tmp_path / "w", Clock(datetime(2026, 11, 22, 8, 0, tzinfo=UTC)), sources)
    weekly.set_schedule({"schedule": {"cadence": "weekly", "hour": 7, "weekday": 0}})  # Mondays at 07:00, set on a Sunday
    weekly._clock.now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # the Core was off on Monday: Wednesday makes that week's briefing, once
    assert weekly.tick() == briefing_id("2026-W48") and weekly.tick() is None
    weekly._clock.now = datetime(2026, 11, 30, 7, 0, tzinfo=UTC)
    assert weekly.tick() == briefing_id("2026-W49")
    with pytest.raises(CoreError):
        weekly.set_schedule({"schedule": {"cadence": "weekly", "hour": 7}})  # a weekly schedule names its day


def test_briefing_spring_gap_runs_once_after_clocks_advance(tmp_path):
    tz = ZoneInfo("Europe/Amsterdam")
    clock = Clock(datetime(2026, 3, 29, 1, 45, tzinfo=tz))
    notifications = []
    svc = BriefingService(tmp_path, Sources().bundle(), clock, notifications.append, tz=tz)
    view = svc.set_schedule({"schedule": {"cadence": "daily", "hour": 2, "minute": 30}})
    assert view["next_at"] == "2026-03-29T01:30:00+00:00"
    clock.now = datetime(2026, 3, 29, 3, 29, tzinfo=tz)
    assert svc.tick() is None
    clock.now = datetime(2026, 3, 29, 3, 30, tzinfo=tz)
    assert svc.tick() == briefing_id("2026-03-29")
    assert svc.tick() is None and len(notifications) == 1


def test_briefing_uses_first_occurrence_in_autumn_and_retains_dedupe_after_restart(tmp_path):
    tz = ZoneInfo("Europe/Amsterdam")
    clock = Clock(datetime(2026, 10, 25, 2, 15, tzinfo=tz))
    sources = Sources().bundle()
    notifications = []
    svc = BriefingService(tmp_path, sources, clock, notifications.append, tz=tz)
    assert svc.set_schedule({"schedule": {"cadence": "daily", "hour": 2, "minute": 30}})["next_at"] == "2026-10-25T00:30:00+00:00"
    clock.now = datetime(2026, 10, 25, 2, 30, tzinfo=tz)
    assert svc.tick() == briefing_id("2026-10-25")
    clock.now = datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=tz)
    restarted = BriefingService(tmp_path, sources, clock, notifications.append, tz=tz)
    assert restarted.tick() is None and len(notifications) == 1


def test_briefing_autumn_first_occurrence_is_due_when_core_restarts_during_the_second_hour(tmp_path):
    tz = ZoneInfo("Europe/Amsterdam")
    clock = Clock(datetime(2026, 10, 25, 1, 0, tzinfo=tz))
    sources = Sources().bundle()
    svc = BriefingService(tmp_path, sources, clock, tz=tz)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 2, "minute": 30}})
    clock.now = datetime(2026, 10, 25, 2, 10, fold=1, tzinfo=tz)
    restarted = BriefingService(tmp_path, sources, clock, tz=tz)
    assert restarted.tick() == briefing_id("2026-10-25")
    assert restarted.tick() is None


def test_briefing_system_timezone_uses_the_same_spring_gap_rule(tmp_path, monkeypatch):
    try:
        with monkeypatch.context() as environment:
            environment.setenv("TZ", "Europe/Amsterdam")
            time.tzset()
            clock = Clock(datetime(2026, 3, 29, 0, 45, tzinfo=UTC))
            svc = BriefingService(tmp_path, Sources().bundle(), clock)
            view = svc.set_schedule({"schedule": {"cadence": "daily", "hour": 2, "minute": 30}})
            assert view["next_at"] == "2026-03-29T01:30:00+00:00"
            assert svc.tick() is None
            clock.now = datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
            assert svc.tick() == briefing_id("2026-03-29")
    finally:
        time.tzset()


def test_briefing_write_failure_keeps_period_due_and_retries_before_notifying(tmp_path, monkeypatch):
    from atlas_core import briefing as module

    clock, sources, offered = Clock(), Sources(), []
    svc = service(tmp_path, clock, sources, offered)
    svc.set_schedule(DAILY)
    clock.at(minute=30)
    path = tmp_path / "briefing.json"
    old = path.read_bytes()

    def refuse(path, candidate):
        raise OSError("fixture: snapshot write refused")

    with monkeypatch.context() as broken:
        broken.setattr(module, "save_json_state", refuse)
        with pytest.raises(OSError):
            svc.tick()
        assert path.read_bytes() == old
        view = svc.view()
        assert view["latest"] is None and view["next_at"] == "2026-11-20T07:30:00+00:00"
        assert offered == []
    produced = svc.tick()
    assert produced == briefing_id("2026-11-20")
    assert svc.tick() is None and [entry.record_id for entry in offered] == [produced]


def test_refused_briefing_schedule_write_preserves_the_previous_owner_choice(tmp_path, monkeypatch):
    from atlas_core import briefing as module

    clock, sources = Clock(), Sources()
    svc = service(tmp_path, clock, sources)
    expected = svc.set_schedule(DAILY)
    path = tmp_path / "briefing.json"
    old = path.read_bytes()

    def refuse(path, state):
        raise OSError("fixture: snapshot write refused")

    monkeypatch.setattr(module, "save_json_state", refuse)
    with pytest.raises(OSError):
        svc.set_schedule({"schedule": None})
    assert svc.view() == expected
    assert path.read_bytes() == old
    assert service(tmp_path, clock, sources).view() == expected


# ---- UC-014 / UC-029: the content --------------------------------------------------------------------------------------------------------------------
def test_the_briefing_is_built_from_local_sources_with_dates_and_figures_by_code_and_weather_and_travel_unavailable(tmp_path, monkeypatch):
    clock, sources = Clock(), Sources()
    svc = service(tmp_path, clock, sources)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7}})

    def no_network(*_a, **_k):
        raise AssertionError("a briefing never opens a socket")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    assert svc.tick() is not None
    view = svc.view()
    monkeypatch.undo()
    validate("Briefing", view, "1.1")
    latest = view["latest"]
    assert latest["period"] == "2026-11-20" and latest["computed_by_code"] is True
    by_area = {s["area"]: s for s in latest["sections"]}
    assert [s["area"] for s in latest["sections"]] == ["attention", "deadlines", "travel", "unusual_expenses", "changes", "weather", "travel_updates"]
    assert [(i["kind"], i["record_id"], i["new"]) for i in by_area["attention"]["items"]] == [("calendar_conflict", "ev-2", True)]
    deadlines = {i["record_id"]: i for i in by_area["deadlines"]["items"]}
    assert set(deadlines) == {"n-tax", "ev-1"}  # yesterday's event, one a month away and one with no offset are not listed
    assert deadlines["n-tax"]["kind"] == "deadline" and deadlines["n-tax"]["days_until"] == 1 and deadlines["n-tax"]["at"] == "2026-11-21T17:00:00+00:00"
    assert deadlines["ev-1"]["kind"] == "event" and deadlines["ev-1"]["days_until"] == 0
    assert [(i["kind"], i["record_id"], i["days_until"]) for i in by_area["travel"]["items"]] == [("trip", "t-1", 1)]
    [expense] = by_area["unusual_expenses"]["items"]
    assert (expense["amount"], expense["typical"], expense["currency"], expense["days_until"]) == ("250.00", "40.00", "EUR", -2)  # exact, and two days ago
    assert by_area["changes"]["counts"] == {"added": 2, "edited": 1, "removed": 0} and by_area["changes"]["not_checked"] == ["finance"]
    for area in ("weather", "travel_updates"):
        assert (by_area[area]["state"], by_area[area]["reason"], by_area[area]["items"]) == ("unavailable", "network_off", [])
    assert {"area": "weather", "reason": "network_off"} in latest["skipped"]


def test_a_source_not_permitted_is_skipped_and_disclosed_and_a_grant_withdrawn_after_the_briefing_withholds_its_details(tmp_path):
    clock, sources = Clock(), Sources()
    sources.finance_state = "denied"
    svc = service(tmp_path, clock, sources)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7}})
    svc.tick()
    off = {s["area"]: s for s in svc.view()["latest"]["sections"]}["unusual_expenses"]
    assert (off["state"], off["reason"], off["items"]) == ("not_permitted", "not_permitted", []) and sources.reads["finance"] == 0
    assert {"area": "unusual_expenses", "reason": "not_permitted"} in svc.view()["latest"]["skipped"]

    sources.finance_state = "ready"
    clock.advance(days=1)
    svc.tick()
    assert {s["area"]: s for s in svc.view()["latest"]["sections"]}["unusual_expenses"]["items"][0]["amount"] == "250.00"
    sources.finance_state = "denied"  # the owner withdrew Finance after the briefing was made
    withheld = svc.view()
    validate("Briefing", withheld, "1.1")
    section = {s["area"]: s for s in withheld["latest"]["sections"]}["unusual_expenses"]
    assert section["state"] == "not_permitted" and section["items"] == [] and "250.00" not in json.dumps(withheld)


def test_an_item_seen_before_is_not_new_an_unusual_expense_is_reported_once_and_a_resolved_item_is_counted(tmp_path):
    clock, sources = Clock(), Sources()
    svc = service(tmp_path, clock, sources)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7}})
    svc.tick()
    clock.advance(days=1)
    svc.tick()
    by_area = {s["area"]: s for s in svc.view()["latest"]["sections"]}
    assert [i["new"] for i in by_area["attention"]["items"]] == [False]  # still open, but not new
    assert by_area["unusual_expenses"]["items"] == [] and by_area["unusual_expenses"]["already_reported"] == 1
    sources.attention_items = []  # the overlap was fixed after the briefing was made
    assert {s["area"]: s for s in svc.view()["latest"]["sections"]}["attention"]["resolved"] == 1


def test_a_briefing_notification_is_content_free_and_held_through_quiet_hours(tmp_path):
    clock, sources, pushed = Clock(FRIDAY.replace(hour=5, minute=50)), Sources(), []
    center = NotificationCenter(tmp_path / "notifications.json", pushed.append, clock)
    svc = BriefingService(tmp_path, sources.bundle(), clock, center.offer, tz=UTC)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 6}})
    clock.at(hour=6, minute=0)
    produced = svc.tick()
    assert pushed == [] and [n.kind for n in center.held] == ["briefing_ready"]  # 06:00 is quiet hours: held, not delivered
    clock.at(hour=7)
    assert center.release_held() == 1 and pushed == [{"k": "briefing_ready", "id": produced}]


# ---- UC-038: the watchers ----------------------------------------------------------------------------------------------------------------------------
class Access:
    def __init__(self) -> None:
        self.on: set[str] = {"documents", "mail"}

    def __call__(self, source_type: str) -> bool:
        return source_type in self.on


def watchers(tmp_path, clock, access, offered=None):
    return SourceWatchers(tmp_path, ["documents", "mail"], access, clock, offered.append if offered is not None else None, tz=UTC)


def test_a_watcher_looks_at_its_cadence_within_its_daily_budget_and_shows_both(tmp_path):
    clock, access = Clock(), Access()
    w = watchers(tmp_path, clock, access)
    w.configure({"watcher_id": "documents", "cadence_minutes": 10, "daily_budget": 2})
    assert w.due("documents", clock())
    w.polled("documents", {}, True, clock())
    clock.advance(minutes=9)
    assert not w.due("documents", clock())
    clock.advance(minutes=1)
    assert w.due("documents", clock())
    w.polled("documents", {}, True, clock())
    clock.advance(minutes=30)
    assert not w.due("documents", clock())  # two looks today: the budget is spent
    listing = w.listing()
    validate("WatcherList", listing, "1.1")
    row = next(r for r in listing["watchers"] if r["watcher_id"] == "documents")
    assert (row["state"], row["cadence_minutes"], row["daily_budget"], row["polls_today"], row["next_poll_at"]) == ("budget_reached", 10, 2, 2, None)
    clock.advance(days=1)
    assert w.due("documents", clock())  # a new day, a new budget
    with pytest.raises(CoreError):
        w.configure({"watcher_id": "documents", "paused": True, "cadence_minutes": 0})
    assert next(r for r in w.listing()["watchers"] if r["watcher_id"] == "documents")["state"] == "active"  # a refused setting changed nothing
    with pytest.raises(CoreError):
        w.configure({"watcher_id": "photos", "paused": True})


def test_a_change_is_reported_once_content_free_and_not_again_after_a_restart(tmp_path):
    clock, access, offered = Clock(), Access(), []
    w = watchers(tmp_path, clock, access, offered)
    assert w.polled("documents", {"doc-a": ("a" * 64, None)}, False, clock()) == 0  # still indexing: no baseline yet
    assert w.polled("documents", {"doc-a": ("a" * 64, None), "doc-b": ("b" * 64, None)}, True, clock()) == 0  # the first complete look is the baseline
    assert w.polled("documents", {"doc-a": ("c" * 64, None), "doc-b": ("b" * 64, None)}, True, clock()) == 1
    assert w.polled("documents", {"doc-a": ("c" * 64, None), "doc-b": ("b" * 64, None)}, True, clock()) == 0  # the same state again: nothing new
    again = watchers(tmp_path, clock, access, offered)  # a restart keeps the baseline
    assert again.polled("documents", {"doc-a": ("c" * 64, None), "doc-b": ("b" * 64, None)}, True, clock()) == 0
    assert [(n.kind, n.record_id) for n in offered] == [("source_changed", "documents")]
    on_disk = (tmp_path / "watchers.json").read_text()
    assert "doc-a" not in on_disk and "c" * 64 not in on_disk  # no source id and no content hash at rest
    assert next(r for r in again.listing()["watchers"] if r["watcher_id"] == "documents")["changes_seen"] == 1


def test_a_revoked_source_stops_its_watcher_before_any_further_read_and_a_new_grant_starts_fresh(tmp_path):
    clock, access, offered = Clock(), Access(), []
    w = watchers(tmp_path, clock, access, offered)
    w.polled("documents", {"doc-a": ("a" * 64, None)}, True, clock())
    w.stop("documents", "source_revoked")  # the Core's purge hook
    access.on.discard("documents")
    clock.advance(hours=1)
    assert not w.due("documents", clock())
    row = next(r for r in w.listing()["watchers"] if r["watcher_id"] == "documents")
    assert (row["state"], row["stop_reason"], row["next_poll_at"]) == ("stopped", "source_revoked", None)
    access.on.add("documents")
    assert w.due("documents", clock())  # a new grant: looked at at once
    assert w.polled("documents", {"doc-z": ("z" * 64, None)}, True, clock()) == 0 and offered == []  # from a fresh baseline: the re-indexing is not a change
    w.configure({"watcher_id": "mail", "paused": True})
    assert not w.due("mail", clock()) and next(r for r in w.listing()["watchers"] if r["watcher_id"] == "mail")["state"] == "paused"


# ---- through a whole Core, over the signed API -----------------------------------------------------------------------------------------------------------
def fin(rid, day, amount):
    return Record(
        rid, "finance", day, f"groceries {rid}", {"amount": amount, "currency": "EUR", "kind": "expense", "category": "groceries", "merchant": "Market"}
    )


class BriefingWorld(OpsWorld):
    def __init__(self, tmp):
        self.finance = InMemoryRecords(
            "finance", [fin("g1", "2026-11-01", "40.00"), fin("g2", "2026-11-02", "38.00"), fin("g3", "2026-11-03", "42.00"), fin("g9", "2026-11-18", "250.00")]
        )
        super().__init__(tmp, records={"finance": (self.finance, KEY + "fin")}, timezone=UTC)


def wait_for(check, rounds=400):
    for _ in range(rounds):
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("did not happen")


def test_the_briefing_routes_are_signed_owner_only_contract_valid_and_survive_a_restart(tmp_path):
    world = BriefingWorld(tmp_path)
    try:
        core = world.build()
        core.start()
        owner = world.client()
        owner.act("calendar.create", {"id": "ev-1", "date": "2026-11-20T15:00:00+00:00", "title": "Dentist", "fields": {"starts": "2026-11-20T15:00:00+00:00"}})
        with pytest.raises(atlas_client.ClientError) as refused:
            world.device().set_briefing_schedule({"cadence": "daily", "hour": 12, "minute": 30})
        assert refused.value.code == "forbidden"
        set_view = owner.set_briefing_schedule({"cadence": "daily", "hour": 12, "minute": 30})
        validate("Briefing", set_view, "1.1")
        assert set_view["latest"] is None and set_view["next_at"] == "2026-11-20T12:30:00+00:00"
        world.clock.advance(1800)
        latest = wait_for(lambda: owner.briefing()["latest"])
        by_area = {s["area"]: s for s in latest["sections"]}
        assert [i["record_id"] for i in by_area["deadlines"]["items"]] == ["ev-1"] and by_area["deadlines"]["items"][0]["days_until"] == 0
        assert by_area["unusual_expenses"]["state"] == "not_permitted" and world.finance.reads == 0  # Finance was never enabled: never read
        kept = wait_for(lambda: [n for n in owner._json("GET", "/v1/notifications")["notifications"] if n["kind"] == "briefing_ready"])
        assert [(n["record_id"], n["suggested_action"]) for n in kept] == [(latest["id"], None)]
        core.close()
        again = world.build()  # a restart: the schedule is kept and the day is not briefed twice
        again.start()
        after = owner.briefing()
        validate("Briefing", after, "1.1")
        assert after["schedule"]["minute"] == 30 and after["latest"]["id"] == latest["id"] and after["next_at"] == "2026-11-21T12:30:00+00:00"
        assert json.loads((tmp_path / "core" / "briefing.json").read_text())["periods"] == ["2026-11-20"]
        world.enable(again, "finance")
        world.clock.advance(86400)
        nxt = wait_for(lambda: next((b for b in [owner.briefing()] if b["latest"]["id"] != latest["id"]), None))
        [expense] = {s["area"]: s for s in nxt["latest"]["sections"]}["unusual_expenses"]["items"]
        assert (expense["record_id"], expense["amount"], expense["typical"], expense["days_until"]) == ("g9", "250.00", "40.00", -3)
    finally:
        world.close()


def test_a_revoked_source_stops_its_watcher_in_the_core_before_any_further_read_and_watchers_are_listed_and_paused_over_the_api(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        core.start()
        owner = world.client()
        world.enable(core, "documents")
        world.wait_indexed(core)
        listing = owner._json("GET", "/v1/watchers")
        validate("WatcherList", listing, "1.1")
        row = next(r for r in listing["watchers"] if r["watcher_id"] == "documents")
        assert row["state"] == "active" and row["cadence_minutes"] == 5 and row["daily_budget"] == 288 and row["polls_today"] >= 1
        with pytest.raises(atlas_client.ClientError) as refused:
            world.device().watchers()
        assert refused.value.code == "forbidden"
        index, calls = core.indexes["documents"], []

        def spied(fn, name):
            def call(*a, **k):
                calls.append(name)
                return fn(*a, **k)

            return call

        looks = ("scan", "detect_arrivals")  # a designated folder is looked at through its arrival journal (UC-039), other sources by a scan
        for name in (*looks, "fingerprints", "apply_arrivals"):
            if hasattr(index, name):
                setattr(index, name, spied(getattr(index, name), name))
        core.designation.withdraw("documents", "request-withdraw-watch")
        calls.clear()
        world.clock.advance(3600)  # well past the cadence
        time.sleep(0.5)  # many background ticks
        assert calls == []  # not one look at the revoked source
        stopped = next(r for r in owner.watchers() if r["watcher_id"] == "documents")
        assert (stopped["state"], stopped["stop_reason"]) == ("stopped", "source_revoked")
        world.enable(core, "documents")
        wait_for(lambda: any(name in calls for name in looks))  # a new grant: the watcher starts again at once
        paused = owner.set_watcher("documents", paused=True, cadence_minutes=15)
        row = next(r for r in paused if r["watcher_id"] == "documents")
        assert (row["state"], row["cadence_minutes"]) == ("paused", 15)
        calls.clear()
        world.clock.advance(3600)
        time.sleep(0.5)
        assert not any(name in calls for name in looks)  # a paused watcher does not look
        with pytest.raises(atlas_client.ClientError) as bad:
            owner.set_watcher("documents", cadence_minutes=0)
        assert bad.value.code == "invalid_request"
    finally:
        world.close()


def test_briefing_saves_no_source_identifiers_or_item_times_and_can_read_an_old_journal(tmp_path):
    clock, sources = Clock(), Sources()
    svc = service(tmp_path, clock, sources)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7}})
    assert svc.tick()
    path = tmp_path / "briefing.json"
    original = path.read_text()
    assert "n-tax" not in original and "2026-11-21T17:00:00+00:00" not in original
    old = json.loads(original)
    (deadline_section,) = [row for row in old["briefings"][0]["sections"] if row["area"] == "deadlines"]
    current = next(item for section in svc.view()["latest"]["sections"] for item in section["items"] if item["record_id"] == "n-tax")
    legacy_key = "deadline:n-tax:2026-11-21T17:00:00+00:00"
    deadline_section["keys"] = [[legacy_key, new] if key == current["id"] else [key, new] for key, new in deadline_section["keys"]]
    old["reported"] = [legacy_key if key == current["id"] else key for key in old["reported"]]
    path.write_text(json.dumps(old))
    restarted = service(tmp_path, clock, sources)
    assert [item for section in restarted.view()["latest"]["sections"] for item in section["items"] if item["record_id"] == "n-tax"] == [current]
    clock.advance(days=1)
    assert restarted.tick()
    assert legacy_key not in path.read_text()  # fresh atomic snapshot removes raw legacy keys


def test_briefing_orders_mixed_offsets_by_instant_not_string():
    sources = Sources()
    sources.records = [
        ("travel", "later", "Later", {"departs": "2026-11-20T08:30:00+00:00"}),
        ("travel", "earlier", "Earlier", {"departs": "2026-11-20T09:00:00+01:00"}),
    ]
    rows = sources.bundle().collect(Clock().now, "daily", UTC)["travel"]["items"]
    assert [row["record_id"] for row in rows] == ["earlier", "later"]
    sources.records[1] = ("travel", "earlier", "Earlier", {"departs": "2026-11-20T08:00:00+00:00"})
    same = sources.bundle().collect(Clock().now, "daily", UTC)["travel"]["items"]
    assert same[0]["key"] == rows[0]["key"]  # changing the offset spelling is not a new event


def test_briefing_marks_imminent_events_and_trips_without_escalating_notifications(tmp_path):
    clock, sources, offered = Clock(), Sources(), []
    sources.records = [
        ("travel", "later-trip", "Later trip", {"departs": "2026-11-21T08:30:00+00:00"}),
        ("travel", "soon-trip", "Soon trip", {"departs": "2026-11-21T06:00:00+00:00"}),
        ("calendar", "soon-event", "Soon event", {"starts": "2026-11-20T08:00:00+00:00"}),
        ("calendar", "later-event", "Later event", {"starts": "2026-11-20T10:00:00+00:00"}),
    ]
    svc = service(tmp_path, clock, sources, offered)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7}})
    assert svc.tick()
    entries = {item["record_id"]: item["priority"] for section in svc.view()["latest"]["sections"] for item in section["items"]}
    assert entries["soon-trip"] == entries["soon-event"] == "urgent"
    assert entries["later-trip"] == entries["later-event"] == "normal"
    assert [n.priority for n in offered] == ["normal"]  # a UI priority does not override quiet hours


def test_malformed_schedule_storage_cannot_enable_briefings_or_crash_startup(tmp_path):
    clock, sources, offered = Clock(), Sources(), []
    state = {
        "schedule": {"cadence": "daily", "hour": True, "minute": 0},
        "set_at": "2026-11-19T07:00:00+00:00",
        "periods": None,
        "reported": {},
        "briefings": "unreadable",
    }
    (tmp_path / "briefing.json").write_text(json.dumps(state))
    svc = service(tmp_path, clock, sources, offered)
    assert svc.view()["schedule"] is None and svc.tick() is None
    assert not offered and not any(sources.reads.values())


def test_inventory_deadlines_are_distinct_local_dates_and_do_not_guess_a_clock_time():
    from zoneinfo import ZoneInfo

    from atlas_core.briefing import upcoming_sections

    zone = ZoneInfo("Europe/Amsterdam")
    current = datetime(2026, 12, 14, 23, 30, tzinfo=UTC)  # next calendar day for the owner
    rows = [("inventory", "item-one", "Desk monitor", {"return_by": "2026-12-15", "warranty_until": "2026-12-15"})]
    items = upcoming_sections(rows, current, "daily", zone)["deadlines"]["items"]
    assert {item["title"] for item in items} == {"Return by 2026-12-15: Desk monitor", "Warranty ends 2026-12-15: Desk monitor"}
    assert len({item["key"] for item in items}) == 2
    assert all(item["days_until"] == 0 and item["priority"] == "urgent" and item["at"] is None for item in items)


def test_selected_briefing_sections_do_not_read_unselected_sources_even_after_reopen(tmp_path):
    clock, sources = Clock(), Sources()
    briefing = service(tmp_path, clock, sources)
    selected = {"cadence": "daily", "hour": 8, "minute": 0, "weekday": None, "areas": ["attention"]}
    briefing.set_schedule({"schedule": selected})
    clock.at(hour=8)
    assert briefing.tick() is not None
    status = briefing.view()
    assert status["schedule"] == selected and [part["area"] for part in status["latest"]["sections"]] == ["attention"]
    assert sources.reads["finance"] == sources.reads["records"] == sources.reads["changes"] == 0
    reopened = service(tmp_path, clock, sources)
    assert reopened.view()["schedule"] == selected
    reopened.set_schedule({"schedule": {**selected, "areas": ["changes"]}})
    assert reopened.view()["latest"]["sections"] == []
    assert sources.reads["finance"] == sources.reads["records"] == sources.reads["changes"] == 0
    with pytest.raises(CoreError):
        reopened.set_schedule({"schedule": {**selected, "areas": ["attention", "attention"]}})


def test_recorded_return_stops_inventory_deadlines_but_legacy_records_still_remind():
    from atlas_core.briefing import upcoming_sections

    current = datetime(2026, 12, 14, 14, tzinfo=UTC)
    fields = {"return_by": "2026-12-14", "warranty_until": "2026-12-15", "serial_ref": "SECRET"}
    rows = [("inventory", "returned", "Returned item", {**fields, "ownership_status": "returned"}), ("inventory", "owned", "Legacy item", fields)]
    items = upcoming_sections(rows, current, "daily", UTC)["deadlines"]["items"]
    assert {item["record_id"] for item in items} == {"owned"}
    assert len(items) == 2 and "SECRET" not in repr(items)


def test_trips_the_owner_marked_visited_or_not_taken_do_not_prompt_departure():
    from atlas_core.briefing import upcoming_sections

    current = datetime(2026, 12, 14, 14, tzinfo=UTC)
    date = "2026-12-15T07:00:00+00:00"
    rows = [("travel", status, status, {"journey_status": status, "starts": date}) for status in ("planned", "visited", "not_taken")]
    rows.append(("travel", "legacy", "Unlabelled trip", {"starts": date}))
    reminders = upcoming_sections(rows, current, "daily", UTC)["travel"]["items"]
    assert {reminder["record_id"] for reminder in reminders} == {"planned", "legacy"}


def test_repair_follow_up_is_local_and_shown_only_for_owned_items_in_repair():
    from atlas_core.briefing import upcoming_sections

    current = datetime(2026, 12, 14, 14, tzinfo=UTC)
    repair = {"repair_due": "2026-12-14", "repair_note": "private reference", "repair_status": "in_progress"}
    rows = [
        ("inventory", "open", "Monitor", {**repair, "ownership_status": "owned"}),
        ("inventory", "sold", "Sold PC", {**repair, "ownership_status": "sold", "return_by": "2026-12-14"}),
        ("inventory", "finished", "Fixed TV", {**repair, "repair_status": "finished"}),
    ]
    items = upcoming_sections(rows, current, "daily", UTC)["deadlines"]["items"]
    assert [(item["title"], item["at"]) for item in items] == [("Repair follow-up 2026-12-14: Monitor", None)]
    assert "private reference" not in repr(items)


def test_planned_bills_briefing_is_opt_in_grant_checked_and_content_free(tmp_path):
    clock, sources = Clock(), Sources()
    bundle = sources.bundle()
    reads = []

    def bills():
        reads.append(sources.finance_state)
        if sources.finance_state == "denied":
            return {"state": "denied"}
        return {
            "state": "ready",
            "bills": [
                {"id": "secret-bill-id", "date": "2026-11-21", "title": "Synthetic private council bill"},
                {"id": "far-bill", "date": "2026-12-25", "title": "Not yet within the briefing"},
            ],
        }

    bundle.bills = bills
    assert "planned_bills" not in bundle.collect(clock(), "daily", UTC)
    assert reads == []
    svc = BriefingService(tmp_path, bundle, clock, tz=UTC)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7, "minute": 30, "areas": ["planned_bills"]}})
    clock.advance(hours=2)
    assert svc.tick() is not None
    opened = svc.view()
    validate("Briefing", opened, "1.1")
    [section] = opened["latest"]["sections"]
    assert section["area"] == "planned_bills"
    [bill] = section["items"]
    assert bill["at"] == "2026-11-21" and bill["kind"] == "bill_due"
    assert bill["title"] == "Review planned bill: Synthetic private council bill"
    persisted = (tmp_path / "briefing.json").read_text()
    assert "secret-bill-id" not in persisted and "Synthetic private council bill" not in persisted
    sources.finance_state = "denied"
    [withheld] = svc.view()["latest"]["sections"]
    assert withheld["state"] == "not_permitted" and withheld["items"] == []


def test_replacing_finance_grant_during_briefing_hides_both_finance_sections():
    clock, sources = Clock(), Sources()
    bundle = sources.bundle()
    grant = "original"

    def changes():
        nonlocal grant
        grant = "replacement"
        return sources.changes()

    bundle.finance_stamp = lambda: grant
    bundle.bills = lambda: {"state": "ready", "bills": [{"id": "test-bill", "date": "2026-11-21", "title": "Synthetic bill"}]}
    bundle.changes = changes
    sections = bundle.collect(clock(), "daily", UTC, ["planned_bills", "unusual_expenses", "changes"])
    assert sources.reads["finance"] == sources.reads["changes"] == 1
    assert sections["planned_bills"]["state"] == sections["unusual_expenses"]["state"] == "not_permitted"
    assert sections["planned_bills"]["items"] == sections["unusual_expenses"]["items"] == []
    assert sections["changes"]["state"] == "ready"


def test_owner_marked_commitments_are_urgent_only_with_open_dated_followups():
    from atlas_core.briefing import upcoming_sections

    current = datetime(2026, 12, 14, 14, tzinfo=UTC)
    base = {"due_on": "2026-12-17", "status": "open", "person": "Synthetic private person", "planned_message": "No outbound message"}
    rows = [
        ("commitments", "high", "Priority", {**base, "follow_up_priority": "high"}),
        ("commitments", "legacy", "Unmarked", base),
        ("commitments", "done", "Resolved", {**base, "follow_up_priority": "high", "status": "resolved"}),
        ("commitments", "undated", "Undated", {**base, "follow_up_priority": "high", "due_on": ""}),
        ("commitments", "too-late", "Outside window", {**base, "follow_up_priority": "high", "due_on": "2026-12-28"}),
    ]
    items = upcoming_sections(rows, current, "weekly", UTC)["deadlines"]["items"]
    assert {item["record_id"]: item["priority"] for item in items} == {"high": "urgent", "legacy": "normal"}
    assert "Synthetic private person" not in repr(items) and "No outbound message" not in repr(items)


def test_date_only_followups_sort_by_known_day_without_inventing_a_clock_time():
    from atlas_core.briefing import _item_order, upcoming_sections

    current = datetime(2026, 12, 14, 14, tzinfo=UTC)
    rows = [
        ("commitments", "last", "Later", {"due_on": "2026-12-17", "status": "open", "follow_up_priority": "high"}),
        ("admin", "middle", "Tomorrow", {"due_on": "2026-12-15", "status": "open"}),
        ("projects", "first", "Overdue", {"due_on": "2026-12-13", "status": "open"}),
    ]
    items = sorted(upcoming_sections(rows, current, "weekly", UTC)["deadlines"]["items"], key=_item_order)
    assert [item["record_id"] for item in items] == ["first", "middle", "last"]
    assert all(item["at"] is None for item in items)


def test_watch_alert_rule_filters_edits_without_hiding_observed_change_counts(tmp_path):
    clock, access, offered = Clock(), Access(), []
    watcher = watchers(tmp_path, clock, access, offered)
    scoped = {"watcher_id": "documents", "alert_mode": "new_only"}
    validate("WatcherSettings", scoped, "1.1")
    watcher.configure(scoped)
    base = {"doc-a": ("a" * 64, None)}
    assert watcher.polled("documents", base, True, clock()) == 0
    edited = {"doc-a": ("b" * 64, None)}
    assert watcher.polled("documents", edited, True, clock()) == 1 and not offered
    expanded = {**edited, "doc-b": ("c" * 64, None)}
    assert watcher.polled("documents", expanded, True, clock()) == 1 and len(offered) == 1
    assert watcher.polled("documents", edited, True, clock()) == 1 and len(offered) == 1  # deleted is not new
    row, *_ = watcher.listing()["watchers"]
    assert row["changes_seen"] == 3 and row["alert_mode"] == "new_only"


def test_scheduled_watch_end_survives_restart_and_refuses_in_flight_changes(tmp_path):
    clock, access, offered = Clock(), Access(), []
    watcher = watchers(tmp_path, clock, access, offered)
    start = clock()
    stop = start + timedelta(minutes=9)
    watcher.configure({"watcher_id": "documents", "stop_after": stop.isoformat()})
    assert watcher.polled("documents", {"doc-a": ("a" * 64, None)}, True, start) == 0
    clock.advance(minutes=9)
    assert watcher.polled("documents", {"doc-a": ("b" * 64, None)}, True, start) == 0 and not offered
    restarted = watchers(tmp_path, clock, access, offered)
    row, *_ = restarted.listing()["watchers"]
    validate("Watcher", row, "1.1")
    assert row["state"] == "stopped" and row["stop_reason"] == "schedule_finished" and row["next_poll_at"] is None
    assert not restarted.permits_notification("documents") and not restarted.due("documents", clock())
    with pytest.raises(CoreError):
        restarted.configure({"watcher_id": "documents", "stop_after": start.isoformat(), "alert_mode": "edited_only"})
    assert restarted.listing()["watchers"][0]["alert_mode"] == "any_change"
    restarted.configure({"watcher_id": "documents", "stop_after": None})
    restarted.polled("documents", {"doc-a": ("different-grant" * 4, None)}, True, clock())
    assert restarted.permits_notification("documents") and not offered


def test_an_owner_pause_blocks_late_local_notifications(tmp_path):
    clock, access, offered = Clock(), Access(), []
    watcher = watchers(tmp_path, clock, access, offered)
    watcher.polled("documents", {"doc-a": ("a" * 64, None)}, True, clock())
    watcher.configure({"watcher_id": "documents", "paused": True})
    assert watcher.polled("documents", {"doc-a": ("b" * 64, None)}, True, clock()) == 0
    assert not watcher.permits_notification("documents") and not offered


@pytest.mark.parametrize(
    "setting",
    [
        {"cadence_minutes": -1},
        {"cadence_minutes": 10**40},
        {"daily_budget": True},
        {"polls_today": -1},
        {"last_poll_at": "9999-12-31T23:59:59Z"},
        {"last_poll_at": "0001-01-01T00:00:00+12:00"},
        {"stop_after": "not-a-date"},
        {"stopped": "schedule_finished"},
        {"day": "not-a-day"},
        {"baseline": {"unexpected": "invalid"}},
    ],
)
def test_invalid_saved_watch_configuration_pauses_and_discloses_no_next_run(tmp_path, setting):
    import json

    state = {"documents": {"paused": False, "cadence_minutes": 30, "daily_budget": 4} | setting}
    (tmp_path / "watchers.json").write_text(json.dumps(state), encoding="utf-8")
    clock, access, offered = Clock(), Access(), []
    watch = watchers(tmp_path, clock, access, offered)
    listing = watch.listing()
    validate("WatcherList", listing, "1.1")
    row = next(item for item in listing["watchers"] if item["watcher_id"] == "documents")
    assert row["state"] == "paused" and row["next_poll_at"] is None
    assert not watch.due("documents", clock())
    assert watch.polled("documents", {"one": ("changed", None)}, True, clock()) == 0
    assert not offered


def test_bad_saved_watch_file_needs_explicit_resume_but_keeps_fresh_defaults_for_new_install(tmp_path):
    clock, access = Clock(), Access()
    assert watchers(tmp_path, clock, access).due("documents", clock())
    path = tmp_path / "watchers.json"
    path.write_text("<damaged>", encoding="utf-8")
    watch = watchers(tmp_path, clock, access)
    assert not watch.due("documents", clock()) and not watch.due("mail", clock())
    watch.configure({"watcher_id": "documents", "paused": False})
    after_restart = watchers(tmp_path, clock, access)
    assert after_restart.due("documents", clock()) and not after_restart.due("mail", clock())


def test_expired_watch_cannot_resume_after_clock_rewind_or_an_unrelated_edit(tmp_path):
    clock, access, offered = Clock(), Access(), []
    watch = watchers(tmp_path, clock, access, offered)
    start = clock()
    cutoff = start + timedelta(minutes=10)
    watch.configure({"watcher_id": "documents", "stop_after": cutoff.isoformat()})
    watch.polled("documents", {"a": ("a" * 64, None)}, True, start)
    clock.now = cutoff
    assert not watch.permits_notification("documents")  # reading expiry latches it on disk
    clock.now = start + timedelta(minutes=5)
    restarted = watchers(tmp_path, clock, access, offered)
    restarted.stop("documents", "source_revoked")
    restarted.configure({"watcher_id": "documents", "cadence_minutes": 1})
    assert restarted.listing()["watchers"][0]["stop_reason"] == "schedule_finished"
    assert not restarted.due("documents", clock()) and not restarted.permits_notification("documents")
    assert restarted.polled("documents", {"a": ("b" * 64, None)}, True, clock()) == 0 and not offered
    restarted.configure({"watcher_id": "documents", "stop_after": (cutoff + timedelta(hours=1)).isoformat()})
    assert restarted.due("documents", clock())
    assert restarted.polled("documents", {"a": ("b" * 64, None)}, True, clock()) == 0 and not offered


def test_backward_date_never_restores_a_spent_watch_budget(tmp_path):
    clock, access, offered = Clock(), Access(), []
    watch = watchers(tmp_path, clock, access, offered)
    watch.configure({"watcher_id": "documents", "cadence_minutes": 1, "daily_budget": 1})
    today = clock()
    watch.polled("documents", {"a": ("a" * 64, None)}, True, today)
    assert not watch.due("documents", today)
    clock.now = today - timedelta(days=1)
    assert not watch.due("documents", clock())
    assert watch.polled("documents", {"a": ("b" * 64, None)}, True, clock()) == 0 and not offered
    clock.now = today + timedelta(minutes=2)
    restarted = watchers(tmp_path, clock, access, offered)
    assert not restarted.due("documents", clock())
    assert restarted.polled("documents", {"a": ("b" * 64, None)}, True, clock()) == 0 and not offered
    clock.advance(days=1)
    assert restarted.due("documents", clock())
    assert restarted.polled("documents", {"a": ("b" * 64, None)}, True, clock()) == 1 and len(offered) == 1


def test_a_watch_does_not_record_an_old_grants_snapshot_if_binding_changes_during_comparison(tmp_path):
    clock, offered = Clock(), []
    binding = "first-grant"

    def current(_):
        return binding

    watcher = SourceWatchers(tmp_path, ["documents"], lambda _: True, clock, offered.append, current_binding=current)
    assert watcher.polled("documents", {"a": ("a" * 64, None)}, True, clock(), grant_id=binding) == 0
    before = watcher.listing()

    class ChangeDuringHashing(dict):
        def items(self):
            nonlocal binding
            binding = "replacement-grant"
            return super().items()

    assert watcher.polled("documents", ChangeDuringHashing({"a": ("b" * 64, None)}), True, clock(), grant_id="first-grant") == 0
    assert watcher.listing() == before and not offered
    watcher.stop("documents", "source_revoked")
    assert watcher.polled("documents", {"a": ("b" * 64, None)}, True, clock(), grant_id=binding) == 0
    assert not offered


def test_a_watch_does_not_spend_its_daily_budget_if_its_state_cannot_be_saved(tmp_path, monkeypatch):
    clock, access, offered = Clock(), Access(), []
    watcher = watchers(tmp_path, clock, access, offered)
    assert watcher.polled("documents", {"a": ("a" * 64, None)}, True, clock()) == 0
    before = watcher.listing()
    actual = watcher._save

    def refuse():
        raise OSError("synthetic filesystem failure")

    monkeypatch.setattr(watcher, "_save", refuse)
    with pytest.raises(OSError):
        watcher.polled("documents", {"a": ("b" * 64, None)}, True, clock())
    assert watcher.listing() == before and not offered
    monkeypatch.setattr(watcher, "_save", actual)
    assert watcher.polled("documents", {"a": ("b" * 64, None)}, True, clock()) == 1
    assert len(offered) == 1


def test_a_watcher_does_not_change_config_after_its_owner_loses_access(tmp_path):
    clock, access, offered = Clock(), Access(), []
    watcher = watchers(tmp_path, clock, access, offered)
    before = watcher.listing()
    permitted = iter((True, False))
    with pytest.raises(CoreError, match="forbidden"):
        watcher.configure({"watcher_id": "documents", "paused": True, "cadence_minutes": 15}, owner_active=lambda: next(permitted))
    assert watcher.listing() == before
    assert not (tmp_path / "watchers.json").exists()


def test_a_failed_notice_is_retried_after_restart_without_rereading_or_spending_budget(tmp_path):
    clock, offered = Clock(), []
    binding = "test-live-grant"
    source = "documents"

    def refuse(notice):
        offered.append(notice)
        return "unavailable"

    watcher = SourceWatchers(tmp_path, [source], lambda _: True, clock, refuse, current_binding=lambda _: binding)
    assert watcher.polled(source, {"private-document": ("a" * 64, None)}, True, clock(), grant_id=binding) == 0
    assert watcher.polled(source, {"private-document": ("b" * 64, None)}, True, clock(), grant_id=binding) == 1
    clock.advance(minutes=10)
    assert not watcher.due(source, clock())
    journal = (tmp_path / "watchers.json").read_text()
    assert "private-document" not in journal and "b" * 64 not in journal

    def deliver(notice):
        offered.append(notice)
        return "delivered"

    restored = SourceWatchers(tmp_path, [source], lambda _: True, clock, deliver, current_binding=lambda _: binding)
    assert not restored.due(source, clock())
    before = restored.listing()
    validate("WatcherList", before, "1.1")
    assert before["watchers"][0]["notification_pending"] is True and before["watchers"][0]["next_poll_at"] is None
    assert restored.retry_notifications() == 1 and restored.retry_notifications() == 0
    after = restored.listing()["watchers"][0]
    assert "notification_pending" not in after and after["polls_today"] == before["watchers"][0]["polls_today"]
    assert restored.due(source, clock())
    assert len(offered) == 2 and offered[0] == offered[1]


def test_retry_never_sends_a_notice_from_a_previous_grant(tmp_path):
    clock, offered = Clock(), []
    source = "documents"

    def refuse(notice):
        offered.append(notice)
        return "unavailable"

    watcher = SourceWatchers(tmp_path, [source], lambda _: True, clock, refuse, current_binding=lambda _: "before")
    assert watcher.polled(source, {"note": ("a" * 64, None)}, True, clock(), grant_id="before") == 0
    assert watcher.polled(source, {"note": ("b" * 64, None)}, True, clock(), grant_id="before") == 1
    restored = SourceWatchers(tmp_path, [source], lambda _: True, clock, offered.append, current_binding=lambda _: "after")
    assert restored.retry_notifications() == 0 and len(offered) == 1
    assert json.loads((tmp_path / "watchers.json").read_text())[source]["pending_notification"] is None


def test_saved_briefing_retries_its_notice_without_reading_sources_after_restart(tmp_path):
    clock, sources, offered = Clock(), Sources(), []

    def refuse(notice):
        offered.append(notice)
        return "unavailable"

    first = BriefingService(tmp_path, sources.bundle(), clock, refuse, tz=UTC)
    first.set_schedule(DAILY)
    clock.at(minute=30)
    identifier = first.tick()
    assert identifier is not None and len(offered) == 1
    before = dict(sources.reads)
    second = service(tmp_path, clock, sources, offered)
    assert second.tick() is None and second.tick() is None
    assert sources.reads == before and [n.record_id for n in offered] == [identifier, identifier]


def test_turning_a_briefing_off_cancels_an_undelivered_notice(tmp_path):
    clock, sources, offered = Clock(), Sources(), []
    first = BriefingService(tmp_path, sources.bundle(), clock, lambda _: "unavailable", tz=UTC)
    first.set_schedule(DAILY)
    clock.at(minute=30)
    identifier = first.tick()
    assert identifier is not None and first.permits_notice(identifier)
    first.set_schedule({"schedule": None})
    second = service(tmp_path, clock, sources, offered)
    assert second.tick() is None and not second.permits_notice(identifier) and not offered


def test_signed_briefing_does_not_publish_an_earlier_grants_finance_row(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    world = BriefingWorld(tmp_path)
    try:
        core = world.build()
        own = _api(world, core)
        world.enable(core, "finance")
        own("POST", "/v1/briefing/schedule", {"schedule": {"cadence": "daily", "hour": 12, "minute": 30}})
        world.clock.advance(1800)
        assert core.briefing.tick() is not None
        initial = own("GET", "/v1/briefing")
        cash = next(section for section in initial["latest"]["sections"] if section["area"] == "unusual_expenses")
        assert any("250.00" in repr(item) for item in cash["items"])
        encode = core.api._reply

        def withdraw_after_encoding(status, result, contract, version="1.0"):
            reply = encode(status, result, contract, version)
            if contract == "Briefing":
                core.designation.withdraw("finance", "withdraw-before-briefing-response")
                world.enable(core, "finance")
            return reply

        monkeypatch.setattr(core.api, "_reply", withdraw_after_encoding)
        response = own("GET", "/v1/briefing", status=409)
        assert "latest" not in response and "250.00" not in repr(response)
    finally:
        world.close()


def test_briefing_schedule_does_not_commit_when_owner_lease_is_absent(tmp_path):
    clock, sources = Clock(), Sources()
    briefing = service(tmp_path, clock, sources)
    with pytest.raises(CoreError, match="forbidden"):
        briefing.set_schedule(DAILY, owner_active=lambda: False)
    assert briefing.view()["schedule"] is None
    assert not (tmp_path / "briefing.json").exists()


def test_an_attention_list_over_the_briefing_cap_says_how_many_were_left_out_never_a_silent_drop(tmp_path):
    clock, sources = Clock(), Sources()
    sources.attention_items = [
        {"kind": "calendar_conflict", "record_id": f"ev-{n}", "title": f"Overlap {n}", "priority": "normal", "key": f"conflict:{n}"} for n in range(25)
    ]
    svc = service(tmp_path, clock, sources)
    svc.set_schedule({"schedule": {"cadence": "daily", "hour": 7}})
    svc.tick()
    view = svc.view()
    validate("Briefing", view, "1.1")  # the 1.1 contract accepts the new optional field
    attention = {s["area"]: s for s in view["latest"]["sections"]}["attention"]
    assert len(attention["items"]) == 20  # the briefing cap (MAX_ITEMS) still applies
    assert attention["omitted"] == 5  # PRD-Q09: the owner is told what the cap left out


def test_a_notification_file_with_wrong_typed_fields_starts_empty_instead_of_failing_the_core(tmp_path):  # AUDIT-29
    import json

    from atlas_core.watchers import NotificationCenter

    for damaged in ({"seen": 1}, {"off": 5}, {"seen": None}, {"items": "x", "held": {"a": 1}}):
        path = tmp_path / "notifications.json"
        path.write_text(json.dumps(damaged))
        center = NotificationCenter(path)  # must not raise: a damaged file never stops the Core from starting
        assert center.listing()["notifications"] == []
        assert center.held == []


def test_a_saved_poll_time_in_the_future_does_not_stall_the_watcher(tmp_path):  # AUDIT-30
    import json
    from datetime import timedelta

    from atlas_core.source_watch import SourceWatchers

    now = datetime(2026, 12, 21, 9, tzinfo=UTC)
    (tmp_path / "watchers.json").write_text(
        json.dumps({"documents": {"paused": False, "last_poll_at": (now + timedelta(days=200)).isoformat(), "day": now.date().isoformat(), "polls_today": 1}})
    )
    watchers = SourceWatchers(tmp_path, ["documents"], lambda source: True, lambda: now)
    row = watchers.listing()["watchers"][0]
    assert watchers.due("documents", now) is True  # a poll time the clock has not reached must not freeze the watch for months
    assert row["next_poll_at"] == now.isoformat()
