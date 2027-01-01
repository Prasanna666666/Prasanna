"""UC-038: every source updates at one frequency the owner chooses, and Update now looks at once."""

from datetime import UTC, datetime, timedelta

from atlas_core.contracts import validate
from atlas_core.source_watch import SourceWatchers

START = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
SOURCES = ["mail", "notes", "documents", "photos"]


def _watchers(tmp_path, now):
    return SourceWatchers(tmp_path, SOURCES, lambda _: True, lambda: now[0], tz=UTC)


def _looked(watchers, now, *sources):
    for source in sources:
        assert watchers.due(source, now[0])
        watchers.polled(source, {}, True, now[0])


def _row(watchers, source):
    return next(item for item in watchers.listing()["watchers"] if item["watcher_id"] == source)


def test_every_source_follows_the_chosen_frequency(tmp_path):
    now = [START]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, *SOURCES)
    for source in SOURCES:
        watchers.configure({"watcher_id": source, "cadence_minutes": 60})
        assert watchers.every(source) == 3600.0
    now[0] += timedelta(minutes=59)
    assert not any(watchers.due(source, now[0]) for source in SOURCES)
    now[0] += timedelta(minutes=1)
    assert all(watchers.due(source, now[0]) for source in SOURCES)


def test_update_now_looks_once_even_while_automatic_updates_are_off(tmp_path):
    now = [START]
    watchers = _watchers(tmp_path, now)
    _looked(watchers, now, "mail")
    watchers.configure({"watcher_id": "mail", "paused": True})
    assert watchers.every("mail") is None and watchers.every("gone") is None
    now[0] += timedelta(days=1)
    assert not watchers.due("mail", now[0])
    validate("WatcherList", watchers.configure({"watcher_id": "mail", "update_now": True}), "1.1")
    assert _row(watchers, "mail")["updating"] is True
    _looked(watchers, now, "mail")
    assert not watchers.due("mail", now[0]) and "updating" not in _row(watchers, "mail")


def test_a_pace_saved_before_gives_way_to_the_common_frequency(tmp_path):
    (tmp_path / "watchers.json").write_text('{"mail": {"paused": false, "cadence_minutes": 1440}}')
    assert _watchers(tmp_path, [START]).every("mail") == 300.0
