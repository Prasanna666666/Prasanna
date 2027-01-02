"""Reviewer P1 (PR #8 comment 7988655889): the Apple export trusted manifest entries, so a manifest entry such as notes/../../owner.txt
could make the export unlink a file outside Apple/. These tests use synthetic data in temporary folders; the Apple backends are fakes."""

import json
import sys

sys.path.insert(0, "tests")

from atlas_core import apple_sources as apple

GENERATED = "0123456789abcdef01234567"  # 24 hex characters: the shape the generator writes
ATLAS_NOTE = f"notes/{GENERATED}.txt"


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


def _manifest(root, files):
    apple_dir = root / "Apple"
    apple_dir.mkdir(parents=True, exist_ok=True)
    (apple_dir / apple.MANIFEST).write_text(json.dumps({"files": files}), encoding="utf-8")


def test_a_traversal_entry_cannot_delete_a_file_outside_apple(tmp_path):  # (a) the reviewer's reproduction
    (tmp_path / "owner.txt").write_bytes(b"owner document")
    _manifest(tmp_path, ["notes/../../owner.txt"])
    apple.export(tmp_path, FakeReminders(), FakeNotes())
    assert (tmp_path / "owner.txt").read_bytes() == b"owner document"


def test_a_manifest_claiming_an_owner_file_by_plain_name_is_ignored(tmp_path):  # (b)
    (tmp_path / "Apple" / "notes").mkdir(parents=True)
    (tmp_path / "Apple" / "notes" / "mine.txt").write_bytes(b"owner note")
    (tmp_path / "owner.txt").write_bytes(b"owner document")
    _manifest(tmp_path, ["owner.txt", "notes/mine.txt", ATLAS_NOTE])
    apple.export(tmp_path, FakeReminders(), FakeNotes())
    assert (tmp_path / "owner.txt").read_bytes() == b"owner document"
    assert (tmp_path / "Apple" / "notes" / "mine.txt").read_bytes() == b"owner note"


def test_malformed_entries_are_rejected(tmp_path):  # (c)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "owner.txt").write_bytes(b"owner document")
    (tmp_path / "Apple" / "notes" / "sub").mkdir(parents=True)
    (tmp_path / "Apple" / "notes" / "sub" / "x.txt").write_bytes(b"owner nested")
    entries = [
        str(outside / "owner.txt"),  # absolute path
        "notes\\..\\..\\outside\\owner.txt",  # backslashes
        "notes/sub/x.txt",  # nested folder outside the generated notes shape
        "notes/../../outside/owner.txt",  # traversal
        "reminders.ics/../../outside/owner.txt",  # traversal behind the calendar name
        "",
        None,
        123,
        ["notes/x.txt"],
    ]
    _manifest(tmp_path, entries)
    apple.export(tmp_path, FakeReminders(), FakeNotes())
    assert (outside / "owner.txt").read_bytes() == b"owner document"
    assert (tmp_path / "Apple" / "notes" / "sub" / "x.txt").read_bytes() == b"owner nested"


def test_a_manifest_with_non_list_files_is_ignored(tmp_path):  # (c) a malformed manifest owns nothing
    (tmp_path / "owner.txt").write_bytes(b"owner document")
    _manifest(tmp_path, "notes/../../owner.txt")
    apple.export(tmp_path, FakeReminders(), FakeNotes())
    assert (tmp_path / "owner.txt").read_bytes() == b"owner document"


def test_a_symlink_entry_is_never_followed_or_unlinked(tmp_path):  # (d)
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"owner document")
    notes_dir = tmp_path / "Apple" / "notes"
    notes_dir.mkdir(parents=True)
    link = notes_dir / f"{GENERATED}.txt"
    link.symlink_to(outside)
    _manifest(tmp_path, [ATLAS_NOTE])
    apple.export(tmp_path, FakeReminders(), FakeNotes())
    assert outside.read_bytes() == b"owner document"
    assert link.is_symlink()


def test_an_export_from_a_folder_with_no_manifest_still_works(tmp_path):  # (e)
    report = apple.export(
        tmp_path, FakeReminders([apple.Reminder("Renew passport", "20261105", "", False, "Home")]), FakeNotes([apple.Note("Trip", "Lisbon.", "Travel")])
    )
    assert report["reminders"] == 1 and report["notes"] == 1
    assert (tmp_path / "Apple" / apple.REMINDERS_FILE).is_file()
    assert len(list((tmp_path / "Apple" / apple.NOTES_FOLDER).glob("*.txt"))) == 1
    assert (tmp_path / "Apple" / apple.MANIFEST).is_file()
