"""Apple Reminders and Notes as read-only sources, written into the documents folder (Apple/) and found by the document index. The Apple
backends are replaced by fakes here; the real EventKit and Notes calls run only on macOS with the owner's permission. Synthetic data only."""

import sys
from datetime import UTC, date, datetime

import pytest

sys.path.insert(0, "tests")
from test_ask_workforce import DomainWorld

from atlas_core import apple_sources as apple
from atlas_core.document_formats import EXTRACTORS


class FakeReminders:
    def __init__(self, items=None, fail=None):
        self.items, self.fail = items or [], fail

    def reminders(self):
        if self.fail:
            raise apple.BackendUnavailable(self.fail)
        return self.items


class FakeNotes:
    def __init__(self, items=None, fail=None):
        self.items, self.fail = items or [], fail

    def notes(self):
        if self.fail:
            raise apple.BackendUnavailable(self.fail)
        return self.items


PASSPORT = apple.Reminder("Renew passport", "20261105", "Bring the old one; photos are in the drawer", False, "Home")
BOILER = apple.Reminder("Pay boiler service, 120 EUR", None, "", True, "Home")
TRIP = apple.Note("Trip ideas", "Lisbon in May.\n\nCheck the tram pass prices.", "Travel")


def test_reminders_are_one_calendar_task_each_with_escaped_text():
    data = apple.reminders_ics([PASSPORT, BOILER]).decode()
    assert data.count("BEGIN:VTODO") == 2 and "SUMMARY:Renew passport" in data and "DUE;VALUE=DATE:20261105" in data
    assert "STATUS:COMPLETED" in data and "SUMMARY:Pay boiler service\\, 120 EUR" in data  # the comma is escaped, as the calendar format requires
    result = EXTRACTORS[".ics"].extract(data.encode())
    assert len(result.blocks) == 2


def test_a_note_is_plain_text_with_paragraphs_as_blocks():
    result = EXTRACTORS[".txt"].extract(apple.note_text(TRIP))
    assert b"Travel / Trip ideas" in apple.note_text(TRIP)
    assert len(result.blocks) == 3


def test_html_bodies_are_reduced_to_their_text():
    assert apple.plain("<div>Buy <b>milk</b></div><div>Eggs</div>").replace("\n", " ").split() == ["Buy", "milk", "Eggs"]


def test_an_unavailable_source_writes_nothing_and_says_why(tmp_path):
    report = apple.export(tmp_path, FakeReminders(fail="reminders_permission"), FakeNotes(fail="not_macos"))
    assert report == {"reminders": "reminders_permission", "notes": "not_macos"}
    assert not (tmp_path / "Apple" / apple.REMINDERS_FILE).exists()


def test_the_backends_refuse_to_run_off_macos(monkeypatch):
    monkeypatch.setattr(apple.sys, "platform", "linux")
    with pytest.raises(apple.BackendUnavailable) as refused:
        apple.EventKitReminders().reminders()
    assert refused.value.reason == "not_macos"
    with pytest.raises(apple.BackendUnavailable):
        apple.AppleScriptNotes().notes()


def test_a_deleted_note_is_removed_from_the_folder(tmp_path):
    apple.export(tmp_path, FakeReminders(), FakeNotes([TRIP, apple.Note("Old", "gone", "Travel")]))
    assert len(list((tmp_path / "Apple" / "notes").glob("*.txt"))) == 2
    apple.export(tmp_path, FakeReminders(), FakeNotes([TRIP]))
    assert len(list((tmp_path / "Apple" / "notes").glob("*.txt"))) == 1


def test_a_reminder_and_a_note_are_found_through_the_document_index(tmp_path):
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    apple.export(world.docs, FakeReminders([PASSPORT]), FakeNotes([TRIP]))
    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    index.scan()
    index.run(10)
    try:
        assert any("Renew passport" in hit["text"] for hit in index.search("documents", "passport"))
        assert any("tram pass" in hit["text"] for hit in index.search("documents", "tram pass"))
    finally:
        world.close()


def test_without_the_documents_grant_nothing_is_read_or_written(tmp_path):
    reads = []

    class Spy(FakeReminders):
        def reminders(self):
            reads.append("reminders")
            return super().reminders()

    report = apple.export(tmp_path, Spy([PASSPORT]), FakeNotes([TRIP]), permitted=lambda: False)
    assert report == {"reminders": "not_permitted", "notes": "not_permitted"}
    assert reads == [] and not (tmp_path / "Apple").exists()
    report = apple.export(tmp_path, Spy([PASSPORT]), FakeNotes([TRIP]), permitted=lambda: True)
    assert report == {"reminders": 1, "notes": 1} and (tmp_path / "Apple" / apple.REMINDERS_FILE).exists()


DENTIST = apple.Event("Dentist, Dr. Vos", datetime(2026, 12, 28, 14, 30, tzinfo=UTC), datetime(2026, 12, 28, 15, 0, tzinfo=UTC), "Main Street 4", "Home")
BIRTHDAY = apple.Event("Sam's birthday", date(2026, 12, 29), calendar="Birthdays")


class FakeCalendar(FakeNotes):
    def events(self):
        if self.fail:
            raise apple.BackendUnavailable(self.fail)
        return self.items


def test_calendar_events_and_open_reminders_reach_the_day_and_finished_ones_do_not(tmp_path):  # APL-01, WTH-03
    report = apple.export(tmp_path, FakeReminders([PASSPORT, BOILER]), FakeNotes(), calendar=FakeCalendar([BIRTHDAY, DENTIST]))
    assert report == {"reminders": 2, "notes": 0, "calendar": 2}
    assert apple.day_records(tmp_path) == [
        ("calendar", "Dentist, Dr. Vos", {"starts": "2026-12-28T14:30:00+00:00"}),
        ("calendar", "Sam's birthday", {"starts": "2026-12-29"}),
        ("commitments", "Renew passport", {"due_on": "2026-11-05"}),
    ]
    blocks = EXTRACTORS[".ics"].extract((tmp_path / "Apple" / apple.CALENDAR_FILE).read_bytes())
    assert "Main Street 4" in str(blocks)


def test_a_calendar_that_is_not_allowed_keeps_the_last_copy_and_a_file_of_the_owner_is_never_read_or_replaced(tmp_path):
    apple.export(tmp_path, FakeReminders(), FakeNotes(), calendar=FakeCalendar([DENTIST]))
    refused = apple.export(tmp_path, FakeReminders(), FakeNotes(), calendar=FakeCalendar(fail="calendar_permission"))
    assert refused["calendar"] == "calendar_permission" and len(apple.day_records(tmp_path)) == 1
    other = tmp_path / "other"
    (other / "Apple").mkdir(parents=True)
    (other / "Apple" / apple.CALENDAR_FILE).write_text("BEGIN:VEVENT\nSUMMARY:Mine\nDTSTART:20261228T100000Z\nEND:VEVENT")
    assert apple.export(other, FakeReminders(), FakeNotes(), calendar=FakeCalendar([DENTIST]))["calendar"] == "existing_file_not_owned"
    assert apple.day_records(other) == []


def test_the_core_apple_sync_reads_only_under_the_documents_grant_and_feeds_the_document_index(tmp_path, monkeypatch):  # APL-01, app level
    reads = []

    class SpyReminders(FakeReminders):
        def reminders(self):
            reads.append("reminders")
            return super().reminders()

    monkeypatch.setattr(apple, "EventKitReminders", lambda: SpyReminders([PASSPORT]))
    monkeypatch.setattr(apple, "AppleScriptNotes", lambda: FakeNotes([TRIP]))
    monkeypatch.setattr(apple, "EventKitCalendar", lambda: FakeCalendar([DENTIST]))
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    core = world.build()
    try:
        assert core.apple_sync() == {"reminders": "not_permitted", "notes": "not_permitted", "calendar": "not_permitted"}  # no documents grant yet
        assert reads == [] and not (world.docs / "Apple").exists()
        world.enable(core, "documents")
        assert core.apple_sync() == {"reminders": 1, "notes": 1, "calendar": 1} and reads == ["reminders"]
        index = core.indexes["documents"]
        index.scan()
        index.run(10)
        assert any("Renew passport" in hit["text"] for hit in index.search("documents", "passport"))
        core.designation.withdraw("documents", "withdraw-before-apple-sync")
        assert core.apple_sync() == {"reminders": "not_permitted", "notes": "not_permitted", "calendar": "not_permitted"} and reads == ["reminders"]
    finally:
        world.close()


def test_the_core_apple_sync_off_macos_reports_each_source_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(apple.sys, "platform", "linux")
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents")
        assert core.apple_sync() == {"reminders": "not_macos", "notes": "not_macos", "calendar": "not_macos"}
        assert not (world.docs / "Apple" / apple.REMINDERS_FILE).exists()
    finally:
        world.close()


def test_the_sync_writes_each_items_apple_id_and_never_a_malformed_one(tmp_path):  # APL-01: the site marks done or adds to these
    good = apple.Reminder("Renew passport", None, "", False, "Home", "x-apple-reminder://5C1E7B2A-0001")
    bad = apple.Reminder("Odd id", None, "", False, "Home", "x-apple-reminder://a\r\nSUMMARY:injected")
    text = apple.reminders_ics([good, bad]).decode()
    assert "UID:x-apple-reminder://5C1E7B2A-0001\r\n" in text and "UID:atlas-reminder-1\r\n" in text and "injected" not in text.split("SUMMARY:Odd id")[0]
    assert (
        apple.note_text(apple.Note("Trip", "Lisbon.", "Travel", "x-coredata://ABCD/ICNote/p42"))
        .decode()
        .endswith("\nApple note id: x-coredata://ABCD/ICNote/p42\n")
    )
    assert "Apple note id" not in apple.note_text(apple.Note("Trip", "Lisbon.", "Travel", "not an id")).decode()
    assert "Apple note id" not in apple.note_text(TRIP).decode()
