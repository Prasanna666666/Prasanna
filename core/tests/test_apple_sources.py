"""Apple Reminders and Notes as read-only sources, written into the documents folder (Apple/) and found by the document index. The Apple
backends are replaced by fakes here; the real EventKit and Notes calls run only on macOS with the owner's permission. Synthetic data only."""

import sys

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
