"""UC-038: mail and notes refresh only when the owner asks; local file watchers retain their incremental cadence."""

from datetime import UTC, datetime, timedelta

import pytest

from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.rules import load_rules
from atlas_core.source_watch import SourceWatchers

EVENING = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
PACE = load_rules().raw["watch_pace"]


def _watchers(tmp_path, now, **more):
    return SourceWatchers(tmp_path, ["mail", "notes", "documents", "photos", "other"], lambda _: True, lambda: now[0], tz=UTC, pace=PACE, **more)


def _looked(watchers, now, *sources):
    for source in sources:
        assert watchers.due(source, now[0])
        watchers.polled(source, {}, True, now[0])


def _row(watchers, source):
    return next(item for item in watchers.listing()["watchers"] if item["watcher_id"] == source)


def test_mail_and_notes_never_run_on_a_clock_schedule(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail", "notes")
    for source in ("mail", "notes"):
        assert _row(watchers, source)["next_poll_at"] is None
        assert not watchers.due(source, now[0] + timedelta(days=30))


def test_mail_and_notes_refresh_once_only_after_the_owner_asks(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail", "notes")
    now[0] += timedelta(minutes=1)
    for source in ("mail", "notes"):
        reply = watchers.configure({"watcher_id": source, "update_now": True})
        validate("WatcherList", reply, "1.1")
        assert _row(watchers, source)["updating"] is True
        assert watchers.due(source, now[0])
        _looked(watchers, now, source)
        assert not watchers.due(source, now[0] + timedelta(days=30))


def test_update_now_looks_once_for_incremental_file_sources(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "documents", "photos")
    now[0] += timedelta(minutes=1)
    reply = watchers.configure({"watcher_id": "documents", "update_now": True})
    validate("WatcherList", reply, "1.1")
    assert _row(watchers, "documents")["updating"] is True
    assert not watchers.due("photos", now[0])
    _looked(watchers, now, "documents")
    assert "updating" not in _row(watchers, "documents") and not watchers.due("documents", now[0] + timedelta(hours=5))


def test_a_paused_owner_requested_source_stays_paused_after_manual_refresh(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail")
    watchers.configure({"watcher_id": "mail", "paused": True})
    now[0] = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)
    restarted = _watchers(tmp_path, now)
    assert _row(restarted, "mail")["state"] == "paused" and not restarted.due("mail", now[0])
    restarted.configure({"watcher_id": "mail", "update_now": True})
    _looked(restarted, now, "mail")
    assert not restarted.due("mail", now[0]) and _row(restarted, "mail")["state"] == "paused"


@pytest.mark.parametrize("body", [{"cadence_minutes": 5}, {"daily_budget": 5}, {"update_now": False}])
def test_a_source_with_an_owner_requested_pace_has_no_automatic_minutes_to_set(tmp_path, body):
    with pytest.raises(CoreError):
        _watchers(tmp_path, [EVENING]).configure({"watcher_id": "mail", **body})


def test_any_other_source_keeps_its_minutes(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "other")
    assert not watchers.due("other", now[0] + timedelta(minutes=4)) and watchers.due("other", now[0] + timedelta(minutes=5))
