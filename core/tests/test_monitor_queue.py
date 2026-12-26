"""PRD-4-03: the one read-only queue across the watch, invoice and follow-up monitors (SYNTHETIC documents and goals; a scripted model; no network).

The queue is built only from what each monitor already keeps. It is ordered by next check, shows what was not recorded as null, and survives a restart.
"""

from __future__ import annotations

from datetime import datetime

from test_follow_up_monitor import World, _seed

from atlas_core.monitor_queue import ENTRY_KEYS, build, follow_up_entries, plan_entry, watch_entries


def test_the_queue_orders_by_next_check_and_keeps_unrecorded_fields_null():
    watch = [
        {"watcher_id": "mail", "next_poll_at": None, "polls_today": 0, "stop_after": None, "state": "paused"},
        {"watcher_id": "documents", "next_poll_at": "2026-12-26T10:05:00+00:00", "polls_today": 3, "stop_after": None, "state": "active"},
    ]
    plan = plan_entry("invoice", "2026-12-26T09:00:00+00:00", 2, "2027-01-31T00:00:00+00:00", "last_receipt")
    follow = follow_up_entries(
        [{"item": "k1", "next_check": "2026-12-26T11:00:00+00:00", "stop_when": "stop-when-resolved", "selected_by": "fixed_rule", "status": "open"}]
    )
    entries = build(watch, [plan, *follow])["entries"]
    assert [(e["monitor"], e["item"]) for e in entries] == [("invoice", "plan"), ("watch", "documents"), ("follow_up", "k1"), ("watch", "mail")]
    assert all(tuple(e) == ENTRY_KEYS for e in entries)
    documents = entries[1]
    assert (documents["check_count"], documents["selected_by"], documents["stop_condition"]) == (3, None, "owner stops or pauses")
    assert entries[2]["check_count"] is None and entries[2]["selected_by"] == "fixed_rule" and entries[2]["stop_condition"] == "stop-when-resolved"
    assert entries[3]["next_check"] is None and entries[3]["status"] == "paused"


def test_the_inputs_are_not_changed_by_building_the_queue():
    watch = [{"watcher_id": "documents", "next_poll_at": None, "polls_today": 0, "stop_after": None, "state": "active"}]
    before = [dict(row) for row in watch]
    build(watch, [])
    assert watch == before and watch_entries(watch)[0]["monitor"] == "watch"


def test_the_queue_lists_each_monitor_from_its_own_ledger(tmp_path, monkeypatch):
    made = World(tmp_path, monkeypatch)
    try:
        _seed(made)
        made.approve()
        made.wake()
        queue = made.core.monitor_queue()["entries"]
        by_monitor = {m: [e for e in queue if e["monitor"] == m] for m in ("watch", "invoice", "follow_up")}
        listed = made.core.source_watch.listing()["watchers"]
        assert sorted(e["item"] for e in by_monitor["watch"]) == sorted(row["watcher_id"] for row in listed)
        assert "documents" in {e["item"] for e in by_monitor["watch"]}
        assert by_monitor["invoice"] == []  # the reviewed plan has follow-up items, so its head row is a follow_up row
        head = [e for e in by_monitor["follow_up"] if e["item"] == "plan"]
        items = [e for e in by_monitor["follow_up"] if e["item"] != "plan"]
        shown = made.rows()
        assert len(items) == len(shown) == 3
        assert all(e["selected_by"] == "local_model" and e["stop_condition"] == "stop-after-deadline" and e["status"] == "open" for e in items)
        assert all(e["check_count"] is None and e["next_check"] for e in items)
        assert len(head) == 1 and head[0]["check_count"] >= 1 and head[0]["selected_by"] is None and head[0]["status"] == "last_receipt"
        assert datetime.fromisoformat(head[0]["stop_condition"]).tzinfo is not None  # the reviewed end of the plan, an exact time
        ordered = [e["next_check"] for e in queue if e["next_check"] is not None]
        assert ordered == sorted(ordered)
    finally:
        made.close()


def test_the_queue_is_the_same_after_a_restart(tmp_path, monkeypatch):
    made = World(tmp_path, monkeypatch)
    try:
        _seed(made)
        made.approve()
        made.wake()
        before = made.core.monitor_queue()
        made.core.close()
        made.core = made.world.build()
        assert made.core.monitor_queue() == before
        assert any(e["monitor"] == "follow_up" and e["item"] != "plan" for e in before["entries"])
    finally:
        made.close()


def test_without_any_reviewed_plan_the_queue_shows_only_the_watchers(tmp_path, monkeypatch):
    made = World(tmp_path, monkeypatch)
    try:
        entries = made.core.monitor_queue()["entries"]
        assert entries and {e["monitor"] for e in entries} == {"watch"}
        assert all(e["selected_by"] is None for e in entries)
    finally:
        made.close()
