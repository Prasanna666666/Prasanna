"""UC-038: mail is updated once each morning (and that can be stopped); documents and photos only when the owner presses Update now."""

from datetime import UTC, datetime, timedelta

import pytest

from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.rules import load_rules
from atlas_core.source_watch import SourceWatchers

EVENING = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
PACE = load_rules().raw["watch_pace"]


def _watchers(tmp_path, now, **more):
    return SourceWatchers(tmp_path, ["mail", "documents", "photos", "other"], lambda _: True, lambda: now[0], tz=UTC, pace=PACE, **more)


def _looked(watchers, now, *sources):
    for source in sources:
        assert watchers.due(source, now[0])
        watchers.polled(source, {}, True, now[0])


def _row(watchers, source):
    return next(item for item in watchers.listing()["watchers"] if item["watcher_id"] == source)


def test_mail_is_updated_once_each_morning_and_the_rest_waits_for_the_owner(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail", "documents", "photos")  # allowed for the first time: read once at once
    assert _row(watchers, "mail")["next_poll_at"].startswith("2026-12-28T05:00") and _row(watchers, "documents")["next_poll_at"] is None
    now[0] = datetime(2026, 12, 28, 4, 59, tzinfo=UTC)
    assert not watchers.due("mail", now[0])
    now[0] = datetime(2026, 12, 28, 5, 0, tzinfo=UTC)
    _looked(watchers, now, "mail")
    for later in (timedelta(hours=1), timedelta(hours=23)):
        assert not watchers.due("mail", now[0] + later)
    assert not watchers.due("documents", now[0] + timedelta(days=30)) and not watchers.due("photos", now[0] + timedelta(days=30))


def test_a_mac_that_slept_through_the_morning_updates_mail_when_it_wakes(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail")
    now[0] = datetime(2026, 12, 28, 9, 40, tzinfo=UTC)
    _looked(watchers, now, "mail")
    assert not watchers.due("mail", now[0] + timedelta(hours=2))


def test_update_now_looks_once(tmp_path):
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


def test_the_morning_mail_update_can_be_stopped_and_mail_still_updates_when_asked(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail")
    watchers.configure({"watcher_id": "mail", "paused": True})
    now[0] = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)
    restarted = _watchers(tmp_path, now)  # the choice is kept over a restart
    assert _row(restarted, "mail")["state"] == "paused" and not restarted.due("mail", now[0])
    restarted.configure({"watcher_id": "mail", "update_now": True})
    _looked(restarted, now, "mail")
    assert not restarted.due("mail", now[0]) and _row(restarted, "mail")["state"] == "paused"
    now[0] += timedelta(days=1)
    restarted.configure({"watcher_id": "mail", "paused": False})
    assert restarted.due("mail", now[0])


@pytest.mark.parametrize("body", [{"cadence_minutes": 5}, {"daily_budget": 5}, {"update_now": False}])
def test_a_source_with_a_pace_has_no_minutes_to_set(tmp_path, body):
    with pytest.raises(CoreError):
        _watchers(tmp_path, [EVENING]).configure({"watcher_id": "documents", **body})


def test_any_other_source_keeps_its_minutes(tmp_path):
    now = [EVENING]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "other")
    assert not watchers.due("other", now[0] + timedelta(minutes=4)) and watchers.due("other", now[0] + timedelta(minutes=5))
