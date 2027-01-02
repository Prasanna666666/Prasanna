"""UC-024: owner-approved dates and preferences are remembered, a message is prepared as a draft only, and commitments are tracked without sending.
Synthetic people and addresses only."""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from conftest import KEY

from atlas_core import mail_compose, occasions
from atlas_core.errors import CoreError
from atlas_core.memory import MemoryStore

TODAY = date(2027, 2, 20)


def store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(tmp_path / "memory.db", KEY, lambda: datetime(2027, 2, 20, 9, tzinfo=UTC), known_source=lambda sid: sid == "doc-0001")


def test_owner_dates_become_tracked_commitments_with_exact_days_left_soonest_first(tmp_path):
    memory = store(tmp_path)
    occasions.remember_date(memory, "Ana Example", "birthday", date(1990, 3, 1))
    occasions.remember_date(memory, "Ben Example", "anniversary", date(2015, 2, 25))
    occasions.remember_date(memory, "Cy Example", "visit", date(2027, 2, 18), yearly=False)  # a promised visit, now overdue
    occasions.remember_date(memory, "Dee Example", "birthday", date(1988, 9, 9))  # outside the window
    due = occasions.commitments(memory, TODAY, within_days=30)
    assert [(c["person"], c["kind"], c["due_on"], c["days_left"], c["overdue"]) for c in due] == [
        ("Cy Example", "visit", "2027-02-18", -2, True),
        ("Ben Example", "anniversary", "2027-02-25", 5, False),
        ("Ana Example", "birthday", "2027-03-01", 9, False),
    ]


def test_a_29_february_date_falls_on_28_february_in_a_common_year_and_a_passed_date_comes_round_next_year(tmp_path):
    memory = store(tmp_path)
    occasions.remember_date(memory, "Leap Example", "birthday", date(2000, 2, 29))
    occasions.remember_date(memory, "Jan Example", "birthday", date(1999, 1, 5))
    [leap] = occasions.commitments(memory, date(2027, 2, 1), within_days=30)
    assert (leap["due_on"], leap["days_left"]) == ("2027-02-28", 27)
    jan = [c for c in occasions.commitments(memory, TODAY, within_days=366) if c["person"] == "Jan Example"]
    assert jan[0]["due_on"] == "2028-01-05" and jan[0]["days_left"] == 319


def test_a_date_planted_by_a_source_is_never_an_approved_commitment(tmp_path):
    memory = store(tmp_path)
    memory.remember(
        "Birthday of Mallory: 2027-02-21", source={"source_id": "doc-0001"}, topic="occasion|Mallory|birthday|2027-02-21|yearly", category="commitment"
    )
    assert occasions.commitments(memory, TODAY) == []


def test_preferences_are_the_owners_own_statements_about_that_person(tmp_path):
    memory = store(tmp_path)
    occasions.remember_preference(memory, "Ana Example", "Prefers a short handwritten-style note")
    occasions.remember_preference(memory, "Ben Example", "Likes a call, not a message")
    memory.remember("Ana Example likes surprise parties", source={"source_id": "doc-0001"}, topic="person|Ana Example", category="preference")
    assert occasions.preferences(memory, "Ana Example") == ["Prefers a short handwritten-style note"]


def test_a_message_is_prepared_as_an_encrypted_draft_and_nothing_is_sent(tmp_path):
    memory = store(tmp_path)
    occasions.remember_date(memory, "Ana Example", "birthday", date(1990, 3, 1))
    [due] = occasions.commitments(memory, TODAY)
    drafts = mail_compose.DraftStore(tmp_path / "drafts", bytes(range(32)))  # a fixed synthetic draft key
    prepared = occasions.prepare_message(drafts, due, ["ana@example.invalid"], "Happy birthday", "Happy birthday, Ana!")
    assert prepared["sent"] is False and prepared["status"] == "draft" and prepared["for"] == due["memory_id"]
    assert drafts.load(prepared["draft_id"]) == {
        "to": ["ana@example.invalid"],
        "subject": "Happy birthday",
        "body": "Happy birthday, Ana!",
        "for": due["memory_id"],
    }
    [sealed] = [p for p in (tmp_path / "drafts").glob("*.draft") if p.name != "manifest.draft"]
    assert b"Happy birthday" not in sealed.read_bytes()  # kept encrypted inside Atlas
    with pytest.raises(mail_compose.ComposeError):
        occasions.prepare_message(drafts, due, ["not an address"], "Hi", "Hello")


def test_the_module_has_no_way_to_send(tmp_path):
    source = Path(occasions.__file__).read_text(encoding="utf-8")
    imported = {alias.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom) for alias in node.names}
    assert imported.isdisjoint({"send", "send_message", "Sender", "send_draft", "approve", "deliver"})
    assert "smtp" not in source.lower() and "urllib" not in source and "socket" not in source


def test_a_one_off_commitment_is_closed_by_the_owner_and_a_yearly_one_comes_round_again(tmp_path):
    memory = store(tmp_path)
    once = occasions.remember_date(memory, "Cy Example", "visit", date(2027, 2, 22), yearly=False)
    yearly = occasions.remember_date(memory, "Ana Example", "birthday", date(1990, 3, 1))
    # PRD-4-09: closing a one-off erases its memory (category 3), so the core refuses it without the memory.erase approval and erases nothing
    with pytest.raises(CoreError) as refused:
        occasions.mark_done(memory, once["memory_id"])
    assert refused.value.code == "conflict"
    assert memory.get(once["memory_id"])["memory_id"] == once["memory_id"]
    assert occasions.mark_done(memory, yearly["memory_id"])["closed"] is False
    assert [c["person"] for c in occasions.commitments(memory, TODAY)] == ["Cy Example", "Ana Example"]  # the one-off is still open


@pytest.mark.parametrize(
    ("person", "kind"),
    [("", "birthday"), ("Ana|Example", "birthday"), ("A" * 80, "birthday"), ("Ana", "Birthday"), ("Ana", "b"), ("Ana", "birthday|x")],
)
def test_malformed_names_and_kinds_are_refused(tmp_path, person, kind):
    with pytest.raises(CoreError):
        occasions.remember_date(store(tmp_path), person, kind, date(1990, 3, 1))


def test_no_yearly_occurrence_falls_before_its_approved_first_date():
    """PR #8 review finding: a yearly date queried before its first date returned an occurrence before that date (leap-day included)."""
    march = occasions.Occasion("m1", "Ana Example", "birthday", date(2028, 3, 1), True)
    leap = occasions.Occasion("m2", "Leap Example", "birthday", date(2028, 2, 29), True)
    assert march.next_on(date(2027, 2, 20)) == date(2028, 3, 1)
    assert leap.next_on(date(2027, 2, 20)) == date(2028, 2, 29)


def test_an_old_overdue_commitment_is_still_listed_behind_more_than_200_newer_records(tmp_path):
    """PR #8 review finding: the due-date query read only the capped listing, so an old urgent commitment vanished after 200 newer records."""
    from datetime import timedelta

    ticks = iter(range(10_000))
    start = datetime(2027, 2, 20, 9, tzinfo=UTC)
    memory = MemoryStore(tmp_path / "memory.db", KEY, lambda: start + timedelta(seconds=next(ticks)), known_source=lambda sid: sid == "doc-0001")
    occasions.remember_date(memory, "Old Example", "visit", date(2027, 2, 18), yearly=False)  # overdue, stored first
    for n in range(205):
        occasions.remember_date(memory, f"Far Person{n:03d}", "birthday", date(1990, 9, 9))  # newer, outside the window
    due = occasions.commitments(memory, TODAY, within_days=30)
    assert [c["person"] for c in due] == ["Old Example"] and due[0]["overdue"] is True
