"""PRD-4-03 catch-up and offline behaviour of the owner's source watchers (synthetic data, no network, no model).

A watcher only looks when the Core is running. When the Core was off, the next run takes ONE catch-up look at most (within its daily budget), never
replays the looks it missed, keeps an owner pause across the restart, and a change noticed late at night is held through quiet hours and delivered
once in the morning, not again after a restart.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from test_operations_api import OpsWorld
from test_trip_preparation import call

from atlas_core.contracts import validate
from atlas_core.source_watch import SourceWatchers
from atlas_core.watchers import NotificationCenter

KEY = bytes(range(32))  # the notification state file's key in these tests

T0 = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


class Access:
    def __call__(self, source_type: str) -> bool:
        return source_type in {"documents", "mail"}


def watchers(tmp_path, clock, access, offer=None):
    return SourceWatchers(tmp_path, ["documents", "mail"], access, clock, offer, tz=UTC)


def row_of(w, source="documents"):
    listing = w.listing()
    return next(r for r in listing["watchers"] if r["watcher_id"] == source)


def test_a_look_missed_while_the_core_was_off_is_taken_once_at_restart_and_never_backfilled(tmp_path):
    clock, access = Clock(), Access()
    w = watchers(tmp_path, clock, access)
    w.configure({"watcher_id": "documents", "cadence_minutes": 10, "daily_budget": 5})
    assert w.due("documents", clock())
    w.polled("documents", {}, True, clock())
    clock.advance(hours=3)  # the Core is off for three hours: nothing reads the source meanwhile
    again = watchers(tmp_path, clock, access)  # restart
    row = row_of(again)
    assert (row["state"], row["last_poll_at"], row["next_poll_at"], row["polls_today"]) == ("active", T0.isoformat(), clock().isoformat(), 1)
    assert again.due("documents", clock())  # one catch-up look is due at once
    again.polled("documents", {}, True, clock())
    assert not again.due("documents", clock())  # the eighteen missed looks are not replayed: the cadence applies again
    assert row_of(again)["polls_today"] == 2
    clock.advance(minutes=10)
    assert again.due("documents", clock())


def test_a_catch_up_after_restart_still_respects_the_same_day_budget(tmp_path):
    clock, access = Clock(), Access()
    w = watchers(tmp_path, clock, access)
    w.configure({"watcher_id": "documents", "cadence_minutes": 10, "daily_budget": 1})
    assert w.due("documents", clock())
    w.polled("documents", {}, True, clock())
    clock.advance(hours=3)  # still the same local day, the one look is spent
    again = watchers(tmp_path, clock, access)
    row = row_of(again)
    assert (row["state"], row["polls_today"], row["next_poll_at"]) == ("budget_reached", 1, None)
    assert not again.due("documents", clock())  # no catch-up beyond the budget
    clock.advance(days=1)  # the next day a single look is allowed, and only one
    again = watchers(tmp_path, clock, access)
    assert again.due("documents", clock())
    again.polled("documents", {}, True, clock())
    assert not again.due("documents", clock()) and row_of(again)["polls_today"] == 1


def test_a_pause_set_before_the_core_went_off_holds_across_the_restart_and_resume_is_one_catch_up(tmp_path):
    clock, access = Clock(), Access()
    w = watchers(tmp_path, clock, access)
    w.configure({"watcher_id": "documents", "paused": True})
    clock.advance(days=1)  # the Core stays off and the owner's pause is still in force
    again = watchers(tmp_path, clock, access)
    row = row_of(again)
    assert (row["state"], row["polls_today"], row["last_poll_at"], row["next_poll_at"]) == ("paused", 0, None, None)
    assert not again.due("documents", clock())  # a paused watcher does not look
    again.configure({"watcher_id": "documents", "paused": False})
    assert row_of(again)["state"] == "active" and row_of(again)["next_poll_at"] == clock().isoformat()
    assert again.due("documents", clock())
    again.polled("documents", {}, True, clock())
    assert not again.due("documents", clock())


def test_a_change_noticed_in_quiet_hours_is_held_for_the_morning_once_and_not_repeated_after_a_restart(tmp_path):
    clock, access = Clock(datetime(2026, 12, 25, 23, 30, tzinfo=UTC)), Access()
    delivered = []
    center = NotificationCenter(tmp_path / "notifications.json", delivered.append, clock, key=KEY)
    w = watchers(tmp_path, clock, access, center.offer)
    assert w.polled("documents", {"doc-a": ("a" * 64, None)}, True, clock()) == 0  # the first complete look is the baseline
    clock.advance(minutes=10)
    assert w.polled("documents", {"doc-a": ("c" * 64, None)}, True, clock()) == 1  # the change is noticed at 23:40
    assert delivered == [] and len(center.held) == 1  # held through quiet hours, not lost, not delivered
    assert center.release_held() == 0  # still quiet
    clock.now = datetime(2026, 12, 26, 8, 0, tzinfo=UTC)  # morning
    assert center.release_held() == 1
    assert [p["k"] for p in delivered] == ["source_changed"] and delivered[0]["id"] == "documents"
    again_center = NotificationCenter(tmp_path / "notifications.json", delivered.append, clock, key=KEY)
    again = watchers(tmp_path, clock, access, again_center.offer)
    assert again_center.release_held() == 0
    assert again.polled("documents", {"doc-a": ("c" * 64, None)}, True, clock()) == 0  # the same state: nothing new to notice
    assert len(delivered) == 1


def test_the_watcher_item_of_the_route_shows_last_run_next_run_and_the_catch_up(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()  # not started: each round below is explicit
    try:
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        index.run(20)

        def item():
            status, listing = call(world, core, "GET", "/v1/watchers")
            assert status == 200
            validate("WatcherList", listing, "1.1")
            return next(row for row in listing["watchers"] if row["watcher_id"] == "documents")

        core.tick()
        first = item()
        assert first["last_poll_at"] and first["next_poll_at"] > first["last_poll_at"]
        assert "catch_up_due" not in first and "last_poll_catch_up" not in first
        world.clock.advance(3 * 3600)  # the Core could not look for three hours
        due = item()
        assert due["catch_up_due"] is True and due["last_poll_at"] == first["last_poll_at"]
        core.tick()  # one catch-up look
        caught = item()
        assert caught["last_poll_catch_up"] is True and "catch_up_due" not in caught and caught["polls_today"] == due["polls_today"] + 1
        world.clock.advance(caught["cadence_minutes"] * 60)
        core.tick()  # an on-time look clears the mark
        assert "last_poll_catch_up" not in item()
    finally:
        world.close()


def test_the_watched_sources_page_says_a_read_was_a_catch_up():
    from atlas_briefing_web import _watcher_card

    row = {"watcher_id": "documents", "state": "active", "cadence_minutes": 5, "daily_budget": 9, "polls_today": 1}
    assert "catch-up" not in _watcher_card(row)
    assert "The last read was a catch-up" in _watcher_card(row | {"last_poll_catch_up": True})
    assert "A read is overdue" in _watcher_card(row | {"catch_up_due": True})


def test_the_watched_sources_page_makes_no_24_7_claim_for_an_active_paused_or_budget_held_watch():
    from atlas_briefing_web import _watcher_card

    line = "Atlas reads this source only while this Core is running. While it is off, nothing is read and nothing is claimed for that time."
    row = {"watcher_id": "documents", "state": "active", "cadence_minutes": 5, "daily_budget": 9, "polls_today": 1}
    for state in ("active", "paused", "budget_reached"):
        assert line in _watcher_card(row | {"state": state}), state
    assert line not in _watcher_card(row | {"state": "stopped", "stop_reason": "schedule_finished"})
    assert "24/7" not in _watcher_card(row) and "always" not in _watcher_card(row).lower()
