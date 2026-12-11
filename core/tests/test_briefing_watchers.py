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
