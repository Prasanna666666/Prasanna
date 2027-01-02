"""Reviewer ledger items for the Apple exporter (core/src/atlas_core/apple_sources.py), APL-01. Each test reproduces one open item with
synthetic data and fake backends. Items already fixed in the current file are pinned here so they cannot regress."""

import sys

sys.path.insert(0, "tests")

from atlas_core import apple_sources as apple

PASSPORT = apple.Reminder("Renew passport", "20261105", "Bring the old one", False, "Home")
TRIP = apple.Note("Trip ideas", "Lisbon in May.", "Travel")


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


class NeverCallingStore:
    """A reminders store whose fetch callback never arrives."""

    def predicateForRemindersInCalendars_(self, calendars):
        return None

    def fetchRemindersMatchingPredicate_completion_(self, predicate, handler):
        return None


# Item L9: export overwrites Apple/reminders.ics and deletes unrelated notes without an ownership check.
def test_l9_owner_reminders_file_and_owner_note_are_neither_replaced_nor_removed(tmp_path):
    folder = tmp_path / "Apple" / "notes"
    folder.mkdir(parents=True)
    (tmp_path / "Apple" / apple.REMINDERS_FILE).write_bytes(b"OWNER CALENDAR")
    (folder / "owner.txt").write_bytes(b"OWNER NOTE")
    report = apple.export(tmp_path, FakeReminders([PASSPORT]), FakeNotes())
    assert report["reminders"] == "existing_file_not_owned"
    assert (tmp_path / "Apple" / apple.REMINDERS_FILE).read_bytes() == b"OWNER CALENDAR"
    assert (folder / "owner.txt").read_bytes() == b"OWNER NOTE"


# Item L10: notes identity is folder+title only, so same-title notes overwrite each other.
def test_l10_same_title_notes_without_source_ids_are_not_silently_collapsed(tmp_path):
    first = apple.Note("Trip ideas", "Lisbon", "Travel")
    second = apple.Note("Trip ideas", "Porto", "Travel")
    report = apple.export(tmp_path, FakeReminders(), FakeNotes([first, second]))
    assert report["notes"] == "duplicate_note_identity"
    assert not list((tmp_path / "Apple" / "notes").glob("*.txt"))


def test_l10_same_title_notes_with_distinct_ids_are_both_written(tmp_path):
    first = apple.Note("Trip ideas", "Lisbon", "Travel", "x-coredata://A/p1")
    second = apple.Note("Trip ideas", "Porto", "Travel", "x-coredata://A/p2")
    report = apple.export(tmp_path, FakeReminders(), FakeNotes([first, second]))
    assert report["notes"] == 2
    assert len(list((tmp_path / "Apple" / "notes").glob("*.txt"))) == 2


# Item L12: a reminder fetch timeout returns [] and export reports zero reminders.
def test_l12_a_fetch_timeout_raises_instead_of_returning_an_empty_list():
    try:
        apple._fetch(NeverCallingStore(), [], timeout=0.01)
    except apple.BackendUnavailable as unavailable:
        assert unavailable.reason == "reminders_timeout"
    else:
        raise AssertionError("a timed-out fetch returned without raising")


def test_l12_a_timed_out_fetch_writes_no_reminders_file(tmp_path):
    report = apple.export(tmp_path, FakeReminders(fail="reminders_timeout"), FakeNotes())
    assert report["reminders"] == "reminders_timeout"
    assert not (tmp_path / "Apple" / apple.REMINDERS_FILE).exists()


# Item L13: the documents grant is checked once, not at each read or before publish/delete.
def test_l13_revocation_after_the_first_check_writes_nothing(tmp_path):
    answers = iter([True])  # permitted at the start of the export, refused from then on

    def permitted():
        return next(answers, False)

    report = apple.export(tmp_path, FakeReminders([PASSPORT]), FakeNotes([TRIP]), permitted=permitted)
    assert report == {"reminders": "not_permitted", "notes": "not_permitted"}
    assert not (tmp_path / "Apple" / apple.REMINDERS_FILE).exists()
    assert not (tmp_path / "Apple" / "notes").exists() or not list((tmp_path / "Apple" / "notes").glob("*.txt"))


# Item L57: export follows a pre-existing Apple/reminders.ics.tmp symlink and overwrites outside the target.
def test_l57_a_temporary_file_symlink_does_not_redirect_the_write(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    outside = elsewhere / "victim.txt"
    outside.write_bytes(b"OUTSIDE")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "Apple").mkdir()
    (tmp_path / "docs" / "Apple" / (apple.REMINDERS_FILE + ".tmp")).symlink_to(outside)
    report = apple.export(tmp_path / "docs", FakeReminders([PASSPORT]), FakeNotes())
    assert report["reminders"] == 1
    assert outside.read_bytes() == b"OUTSIDE"
    assert (tmp_path / "docs" / "Apple" / apple.REMINDERS_FILE).read_bytes().startswith(b"BEGIN:VCALENDAR")
