"""APL-01, UC-038: the morning update of notes reads the Apple apps and takes in only what that wrote; other new documents wait for the owner."""

from datetime import timedelta

from test_apple_sources import DENTIST, TRIP, FakeCalendar, FakeNotes, FakeReminders
from test_ask_workforce import DomainWorld

from atlas_core import apple_sources as apple


def _names(core):
    index = core.indexes["documents"]
    index.apply_arrivals(50)
    index.run(50)
    return {str(row) for row in index.list_documents()}


def test_the_apple_apps_are_read_with_notes_and_other_new_documents_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(apple, "EventKitReminders", FakeReminders)
    monkeypatch.setattr(apple, "AppleScriptNotes", lambda: FakeNotes([TRIP]))
    monkeypatch.setattr(apple, "EventKitCalendar", lambda: FakeCalendar([DENTIST]))
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents")
        core.indexes["documents"].detect_arrivals()
        before = _names(core)
        (world.docs / "later.txt").write_text("Waits for Update now.")
        core._read_apple_notes("documents")  # another source's update reads no Apple app
        assert not (world.docs / "Apple").exists()
        core._own_change.add("notes")  # a note saved in Atlas is not a reason to read them either
        core._read_apple_notes("notes")
        assert not (world.docs / "Apple").exists()
        core._read_apple_notes("notes")
        after = _names(core)
        assert "calendar.ics" in " ".join(after - before) and "later.txt" not in " ".join(after)
        core.indexes["documents"].detect_arrivals()
        assert "later.txt" in " ".join(_names(core))
    finally:
        world.close()
    assert timedelta(days=300) < apple.EVENTS_AHEAD
