"""Regression tests for the reviewer's data-loss P1 findings in the Apple exporter (core/src/atlas_core/apple_sources.py): owner files
overwritten or deleted, same-title notes collapsed, a temporary-file symlink followed, and a reminder fetch timeout written as an empty
account. Synthetic data only; the Apple backends are fakes."""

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


def test_an_owner_file_at_the_export_path_is_not_overwritten(tmp_path):
    owned = tmp_path / "Apple" / apple.REMINDERS_FILE
    owned.parent.mkdir(parents=True)
    owned.write_bytes(b"OWNER CALENDAR")
    report = apple.export(tmp_path, FakeReminders([PASSPORT]), FakeNotes())
    assert owned.read_bytes() == b"OWNER CALENDAR"
    assert report["reminders"] == "existing_file_not_owned"


def test_an_owner_note_in_the_notes_folder_is_never_deleted(tmp_path):
    notes_dir = tmp_path / "Apple" / apple.NOTES_FOLDER
    notes_dir.mkdir(parents=True)
    (notes_dir / "owner.txt").write_bytes(b"owner note")
    apple.export(tmp_path, FakeReminders(), FakeNotes([TRIP]))
    apple.export(tmp_path, FakeReminders(), FakeNotes())  # the Atlas note is removed, the owner's file stays
    assert (notes_dir / "owner.txt").read_bytes() == b"owner note"


def test_same_title_notes_are_not_silently_collapsed(tmp_path):
    first = apple.Note("Ideas", "First body", "Travel")
    second = apple.Note("Ideas", "Second body", "Travel")
    report = apple.export(tmp_path, FakeReminders(), FakeNotes([first, second]))
    files = list((tmp_path / "Apple" / apple.NOTES_FOLDER).glob("*.txt"))
    assert report["notes"] != 2 or len(files) == 2
    assert report["notes"] == "duplicate_note_identity"


def test_same_title_notes_with_distinct_source_ids_are_both_written(tmp_path):
    first = apple.Note("Ideas", "First body", "Travel", "x-coredata://ABC/p1")
    second = apple.Note("Ideas", "Second body", "Travel", "x-coredata://ABC/p2")
    report = apple.export(tmp_path, FakeReminders(), FakeNotes([first, second]))
    files = list((tmp_path / "Apple" / apple.NOTES_FOLDER).glob("*.txt"))
    assert report["notes"] == 2 and len(files) == 2


def test_a_temporary_file_symlink_cannot_redirect_a_write(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"SENTINEL")
    apple_dir = tmp_path / "docs" / "Apple"
    apple_dir.mkdir(parents=True)
    (apple_dir / (apple.REMINDERS_FILE + ".tmp")).symlink_to(outside)
    apple.export(tmp_path / "docs", FakeReminders([PASSPORT]), FakeNotes())
    assert outside.read_bytes() == b"SENTINEL"


def test_a_reminder_fetch_timeout_is_not_an_empty_account(tmp_path):
    import pytest

    with pytest.raises(apple.BackendUnavailable) as timed_out:
        apple._fetch(NeverCallingStore(), [], timeout=0.01)
    assert timed_out.value.reason == "reminders_timeout"


def test_a_timed_out_reminder_fetch_keeps_the_previous_export(tmp_path):
    apple.export(tmp_path, FakeReminders([PASSPORT]), FakeNotes())
    report = apple.export(tmp_path, FakeReminders(fail="reminders_timeout"), FakeNotes())
    assert report["reminders"] == "reminders_timeout"
    assert b"Renew passport" in (tmp_path / "Apple" / apple.REMINDERS_FILE).read_bytes()
