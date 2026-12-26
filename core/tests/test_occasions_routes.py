"""UC-024 owner routes: record dates and preferences, list open commitments, close one-offs. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, date, datetime  # noqa: F401

import pytest
from conftest import KEY, World
from test_api import Harness
from test_api_v11 import govern_erasure

from atlas_core.mail_compose import DraftStore
from atlas_core.memory import MemoryStore
from atlas_core.service import OccasionsAdapter


def _setup(tmp_path):
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    owner.api._memory = phone.api._memory = store
    drafts = DraftStore(tmp_path / "drafts", bytes(range(32)))
    owner.api._occasions = phone.api._occasions = OccasionsAdapter(store, lambda: world.clock().date(), drafts)
    govern_erasure(owner)  # the memory.erase gate, as the app runs it: an erase is held until approved
    return owner, phone, store


def _approved(owner, path, body):
    """An erasing occasion route: the held answer (needs_approval, nothing erased), the owner's approval, then the retry with approval_id."""
    status, held = owner.json("POST", path, body, version="1.1")
    assert status == 200 and held["status"] == "needs_approval" and held["code"] == "category_3"
    owner.json("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]}, version="1.1")
    return owner.json("POST", path, {**body, "approval_id": held["approval_id"]}, version="1.1")


def test_occasion_routes_are_owner_only_and_need_api_1_1(tmp_path):
    owner, phone, store = _setup(tmp_path)
    try:
        body = {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}
        assert phone.json("POST", "/v1/occasions/date", body, version="1.1")[0] == 403
        assert phone.json("GET", "/v1/occasions", version="1.1")[0] == 403
        assert owner.json("POST", "/v1/occasions/date", body, version="1.0")[0] == 404
    finally:
        store.close()


def test_a_recorded_birthday_is_listed_with_exact_days_left_and_a_one_off_can_be_closed(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        status, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        assert status == 201
        status, once = owner.json("POST", "/v1/occasions/date", {"person": "Ana", "kind": "visit", "on": "2026-11-25", "yearly": False}, version="1.1")
        assert status == 201
        status, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert status == 200 and listed["today"] == "2026-11-20"
        by_id = {row["memory_id"]: row for row in listed["commitments"]}
        assert by_id[made["memory_id"]]["days_left"] == 11 and by_id[made["memory_id"]]["overdue"] is False
        assert by_id[once["memory_id"]]["days_left"] == 5
        status, held = owner.json("POST", "/v1/occasions/done", {"memory_id": once["memory_id"]}, version="1.1")
        assert status == 200 and held["status"] == "needs_approval" and held["code"] == "category_3"  # an unapproved erase is refused
        assert [row["memory_id"] for row in owner.json("GET", "/v1/occasions", version="1.1")[1]["commitments"]].count(once["memory_id"]) == 1
        status, closed = _approved(owner, "/v1/occasions/done", {"memory_id": once["memory_id"]})
        assert status == 200 and closed == {"memory_id": once["memory_id"], "closed": True}
        status, kept = owner.json("POST", "/v1/occasions/done", {"memory_id": made["memory_id"]}, version="1.1")
        assert status == 200 and kept["closed"] is False and kept["reason"] == "yearly"
        _, after = owner.json("GET", "/v1/occasions", version="1.1")
        assert [row["memory_id"] for row in after["commitments"]] == [made["memory_id"]]
    finally:
        store.close()


def test_a_bad_date_and_an_unknown_field_are_refused_and_nothing_is_stored(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        assert owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-02-30"}, version="1.1")[0] == 400
        assert owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "extra": 1}, version="1.1")[0] == 400
        assert owner.json("POST", "/v1/occasions/done", {"memory_id": "mem-0123456789abcdef"}, version="1.1")[0] == 404
        assert owner.json("POST", "/v1/occasions/done", {"memory_id": "missing"}, version="1.1")[0] == 400
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert listed["commitments"] == []
    finally:
        store.close()


def test_the_preference_route_stores_the_owner_words(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        status, made = owner.json("POST", "/v1/occasions/preference", {"person": "Sam", "preference": "likes green tea"}, version="1.1")
        assert status == 201 and made["memory_id"]
    finally:
        store.close()


def test_an_edited_or_malformed_occasion_is_held_back_and_counted_not_listed_wrongly(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        status, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        assert status == 201
        store.correct(made["memory_id"], made["version"], "Sam's birthday moved to 2 Dec")  # an edit that leaves the topic (the date) behind
        store.remember("Bad", topic="occasion|Sam!|birthday|2026-12-01|yearly", category="commitment")
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert listed["commitments"] == []
        assert listed["needs_review"] == 2
    finally:
        store.close()


def test_the_listing_uses_the_owner_civil_date_across_midnight(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        owner.api._occasions = OccasionsAdapter(store, lambda: date(2026, 12, 2))  # the owner's date, not the UTC clock
        owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-02", "yearly": True}, version="1.1")
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert listed["today"] == "2026-12-02" and listed["commitments"][0]["days_left"] == 0
    finally:
        store.close()


def test_a_draft_for_an_open_commitment_is_kept_encrypted_and_never_sent(tmp_path):
    owner, phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        body = {"memory_id": made["memory_id"], "to": ["sam@example.com"], "subject": "Happy birthday", "body": "Synthetic draft text ZEBRA"}
        assert phone.json("POST", "/v1/occasions/draft", body, version="1.1")[0] == 403
        status, draft = owner.json("POST", "/v1/occasions/draft", body, version="1.1")
        assert status == 201 and draft["sent"] is False and draft["status"] == "draft" and draft["for"] == made["memory_id"]
        stored = [f.read_bytes() for f in (tmp_path / "drafts").glob("*.draft")]
        assert stored and all(b"ZEBRA" not in blob for blob in stored)  # encrypted at rest, index included
    finally:
        store.close()


def test_a_draft_is_refused_for_an_unknown_record_or_a_bad_address(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        _, pref = owner.json("POST", "/v1/occasions/preference", {"person": "Sam", "preference": "likes green tea"}, version="1.1")
        base = {"to": ["sam@example.com"], "subject": "Hi", "body": "Text"}
        assert owner.json("POST", "/v1/occasions/draft", {**base, "memory_id": pref["memory_id"]}, version="1.1")[0] == 404
        assert owner.json("POST", "/v1/occasions/draft", {**base, "memory_id": "mem-0123456789abcdef"}, version="1.1")[0] == 404
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        assert owner.json("POST", "/v1/occasions/draft", {**base, "memory_id": made["memory_id"], "to": ["not-an-address"]}, version="1.1")[0] == 400
    finally:
        store.close()


def test_the_listing_reads_the_store_once_so_an_edit_between_reads_cannot_split_the_answer():
    from atlas_core import occasions

    before = {
        "memory_id": "mem-0123456789abcdef",
        "text": "Birthday of Sam: 2026-12-01 (yearly)",
        "topic": "occasion|Sam|birthday|2026-12-01|yearly",
        "category": "commitment",
        "provenance": {"kind": "owner_statement"},
        "version": 1,
    }
    after = {**before, "text": "Edited text", "topic": "occasion|Sam|birthday|2026-12-01|yearly"}

    class Interleaved:
        def __init__(self):
            self.reads = 0

        def search(self, *_args, **_kwargs):
            self.reads += 1
            return {"items": [before] if self.reads == 1 else [after]}

    store = Interleaved()
    out = occasions.listing(store, date(2026, 11, 20))
    assert store.reads == 1  # one read: rows and held count come from the same snapshot
    assert out["commitments"][0]["days_left"] == 11 and out["needs_review"] == 0


def test_a_draft_is_refused_for_an_occasion_shaped_memory_that_is_not_a_commitment(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        made = store.remember(
            "Birthday of Sam: 2026-12-01 (yearly)",
            topic="occasion|Sam|birthday|2026-12-01|yearly",
            category="preference",
        )
        base = {"to": ["sam@example.com"], "subject": "Hi", "body": "Text"}
        assert owner.json("POST", "/v1/occasions/draft", {**base, "memory_id": made["memory_id"]}, version="1.1")[0] == 404
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert listed["commitments"] == []
    finally:
        store.close()


class _CrashBetweenSteps(MemoryStore):
    """A store whose process fails after the new record is written and before the old one is removed."""

    def _between_replace_steps(self) -> None:
        raise RuntimeError("simulated crash between the two steps")


def test_a_failure_between_the_two_reschedule_steps_leaves_exactly_one_active_commitment(tmp_path):
    from atlas_core import occasions

    world = World(tmp_path, [])
    store = _CrashBetweenSteps(tmp_path / "crash.db", KEY, world.clock)
    try:
        original = occasions.remember_date(store, "Sam", "birthday", date(2026, 12, 1), yearly=True)
        before = [row["memory_id"] for row in occasions.listing(store, date(2026, 11, 20))["commitments"]]
        with pytest.raises(RuntimeError):
            occasions.reschedule(store, original["memory_id"], date(2026, 12, 5), original["version"])
        active = store.search("", category="commitment", limit=None)["items"]
        assert [item["memory_id"] for item in active] == [original["memory_id"]]  # the old record survives, no new one is active
        assert [row["memory_id"] for row in occasions.listing(store, date(2026, 11, 20))["commitments"]] == before
        assert [row["memory_id"] for row in occasions.listing(store, date(2026, 11, 20))["commitments"]] == [original["memory_id"]]
    finally:
        store.close()


def test_a_reschedule_is_one_new_record_and_the_old_date_is_gone(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        status, moved = owner.json(
            "POST", "/v1/occasions/reschedule", {"memory_id": made["memory_id"], "on": "2026-12-05", "expected_version": made["version"]}, version="1.1"
        )
        assert status == 201 and moved["replaces"] == made["memory_id"]
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert [(row["memory_id"], row["due_on"]) for row in listed["commitments"]] == [(moved["memory_id"], "2026-12-05")]
        assert (
            owner.json(
                "POST", "/v1/occasions/reschedule", {"memory_id": made["memory_id"], "on": "2026-12-05", "expected_version": made["version"]}, version="1.1"
            )[0]
            == 404
        )
    finally:
        store.close()


def test_a_draft_list_shows_no_body_and_only_the_open_route_reveals_it(tmp_path):
    owner, phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        _, draft = owner.json(
            "POST", "/v1/occasions/draft", {"memory_id": made["memory_id"], "to": ["sam@example.com"], "subject": "Hi", "body": "BODY-TEXT"}, version="1.1"
        )
        _, listed = owner.json("GET", "/v1/occasions/drafts", version="1.1")
        (row,) = listed["drafts"]
        assert "body" not in row and row["for"] == made["memory_id"] and row["sent"] is False
        assert phone.json("POST", "/v1/occasions/draft/open", {"draft_id": draft["draft_id"]}, version="1.1")[0] == 403
        status, opened = owner.json("POST", "/v1/occasions/draft/open", {"draft_id": draft["draft_id"]}, version="1.1")
        assert status == 200 and opened["body"] == "BODY-TEXT" and opened["sent"] is False
        assert owner.json("POST", "/v1/occasions/draft/open", {"draft_id": "occasion-0123456789abcdef"}, version="1.1")[0] == 404
        assert owner.json("POST", "/v1/occasions/draft/discard", {"draft_id": draft["draft_id"]}, version="1.1") == (
            200,
            {"draft_id": draft["draft_id"], "discarded": True},
        )
        assert owner.json("GET", "/v1/occasions/drafts", version="1.1")[1]["drafts"] == []
    finally:
        store.close()


def test_a_held_record_is_listed_with_its_reason_and_the_owner_can_discard_it(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        store.correct(made["memory_id"], made["version"], "Sam's birthday moved to 2 Dec")
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert (
            listed["held"] == [{"memory_id": made["memory_id"], "reason": "edited", "version": made["version"] + 1}] and listed["needs_review"] == 1
        )  # UC-024: the version the repair form needs
        assert owner.json("POST", "/v1/occasions/held/discard", {"memory_id": "mem-0123456789abcdef"}, version="1.1")[0] == 404
        status, held_answer = owner.json("POST", "/v1/occasions/held/discard", {"memory_id": made["memory_id"]}, version="1.1")
        assert status == 200 and held_answer["status"] == "needs_approval" and held_answer["code"] == "category_3"  # refused until approved
        assert [row["memory_id"] for row in owner.json("GET", "/v1/occasions", version="1.1")[1]["held"]] == [made["memory_id"]]
        status, gone = _approved(owner, "/v1/occasions/held/discard", {"memory_id": made["memory_id"]})
        assert status == 200 and gone == {"memory_id": made["memory_id"], "discarded": True}
        assert owner.json("GET", "/v1/occasions", version="1.1")[1]["held"] == []
    finally:
        store.close()


def test_a_reschedule_over_a_concurrent_change_is_a_conflict_and_replaces_nothing(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        seen = listed["commitments"][0]["version"]
        # two owner corrections: the first holds the record back, the second restores its text. The record is valid again, at version 3.
        store.correct(made["memory_id"], made["version"], "Birthday of Sam: 2026-12-01 (yearly), edited")
        store.correct(made["memory_id"], made["version"] + 1, "Birthday of Sam: 2026-12-01 (yearly)")
        status, body = owner.json(
            "POST", "/v1/occasions/reschedule", {"memory_id": made["memory_id"], "on": "2026-12-05", "expected_version": seen}, version="1.1"
        )
        assert status == 409 and body["code"] == "conflict"
        remaining = store.search("", category="commitment", limit=None)["items"]
        assert [item["memory_id"] for item in remaining] == [made["memory_id"]]  # nothing replaced: the old record is still the only one
        assert remaining[0]["version"] == seen + 2
    finally:
        store.close()


def test_a_draft_follows_its_commitment_to_the_new_date(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        _, draft = owner.json(
            "POST", "/v1/occasions/draft", {"memory_id": made["memory_id"], "to": ["sam@example.com"], "subject": "Hi", "body": "Text"}, version="1.1"
        )
        _, moved = owner.json(
            "POST", "/v1/occasions/reschedule", {"memory_id": made["memory_id"], "on": "2026-12-05", "expected_version": made["version"]}, version="1.1"
        )
        _, listed = owner.json("GET", "/v1/occasions/drafts", version="1.1")
        (row,) = listed["drafts"]
        assert row["draft_id"] == draft["draft_id"] and row["for"] == moved["memory_id"] and row["link"] == "current"
    finally:
        store.close()


def test_a_draft_whose_commitment_was_closed_is_shown_as_archived(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": False}, version="1.1")
        owner.json("POST", "/v1/occasions/draft", {"memory_id": made["memory_id"], "to": ["sam@example.com"], "subject": "Hi", "body": "Text"}, version="1.1")
        assert owner.json("POST", "/v1/occasions/done", {"memory_id": made["memory_id"]}, version="1.1")[1]["status"] == "needs_approval"
        _, listed = owner.json("GET", "/v1/occasions/drafts", version="1.1")
        assert [row["link"] for row in listed["drafts"]] == ["current"]  # refused erase: the commitment is still open
        assert _approved(owner, "/v1/occasions/done", {"memory_id": made["memory_id"]})[1]["closed"] is True
        _, listed = owner.json("GET", "/v1/occasions/drafts", version="1.1")
        assert [row["link"] for row in listed["drafts"]] == ["archived"]
    finally:
        store.close()


def test_a_held_record_discard_over_a_later_change_is_a_conflict_and_removes_nothing(tmp_path):
    from atlas_core import occasions
    from atlas_core.errors import CoreError

    world = World(tmp_path, [])
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    try:
        made = occasions.remember_date(store, "Sam", "birthday", date(2026, 12, 1), yearly=True)
        held = store.correct(made["memory_id"], made["version"], "Birthday of Sam: 2026-12-01 (yearly), edited")  # now held
        store.correct(made["memory_id"], held["version"], "Birthday of Sam: 2026-12-01 (yearly)")  # valid again, version moves on
        with pytest.raises(CoreError) as refused:
            store.delete_at_version(made["memory_id"], held["version"])  # the version the discard read
        assert refused.value.code == "conflict"
        assert [item["memory_id"] for item in store.search("", category="commitment", limit=None)["items"]] == [made["memory_id"]]
    finally:
        store.close()


def test_a_held_record_is_removed_only_at_the_version_it_was_read(tmp_path):
    from atlas_core import occasions
    from atlas_core.errors import CoreError

    world = World(tmp_path, [])
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    try:
        made = occasions.remember_date(store, "Sam", "birthday", date(2026, 12, 1), yearly=True)
        held = store.correct(made["memory_id"], made["version"], "Birthday of Sam: 2026-12-01 (yearly), edited")
        with pytest.raises(CoreError) as refused:
            occasions.discard_held(store, made["memory_id"])  # PRD-4-09: an erase is refused without the memory.erase approval
        assert refused.value.code == "conflict"
        listed = store.search("", category="commitment", limit=None)["items"]
        assert [(item["memory_id"], item["version"]) for item in listed] == [(made["memory_id"], held["version"])]  # still held, nothing erased
        with pytest.raises(CoreError) as stale:
            store.delete_at_version(made["memory_id"], made["version"])  # a version the owner did not read is refused
        assert stale.value.code == "conflict"
        store.delete_at_version(made["memory_id"], held["version"])  # the version that was read: removed
        assert store.search("", category="commitment", limit=None)["items"] == []
        assert held["version"] == made["version"] + 1
    finally:
        store.close()


def test_an_owner_edits_a_draft_and_it_stays_linked_and_unsent(tmp_path):
    owner, phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        _, draft = owner.json(
            "POST", "/v1/occasions/draft", {"memory_id": made["memory_id"], "to": ["sam@example.com"], "subject": "Hi", "body": "First"}, version="1.1"
        )
        edit = {"draft_id": draft["draft_id"], "to": ["sam@example.org"], "subject": "Hello", "body": "EDITED-BODY"}
        assert phone.json("POST", "/v1/occasions/draft/edit", edit, version="1.1")[0] == 403
        status, detail = owner.json("POST", "/v1/occasions/draft/edit", edit, version="1.1")
        assert status == 200 and detail["body"] == "EDITED-BODY" and detail["for"] == made["memory_id"] and detail["sent"] is False
        _, listed = owner.json("GET", "/v1/occasions/drafts", version="1.1")
        assert "body" not in listed["drafts"][0] and listed["drafts"][0]["subject"] == "Hello"
        assert owner.json("POST", "/v1/occasions/draft/edit", {**edit, "to": ["not-an-address"]}, version="1.1")[0] == 400
        assert owner.json("POST", "/v1/occasions/draft/edit", {**edit, "draft_id": "occasion-0123456789abcdef"}, version="1.1")[0] == 404
    finally:
        store.close()


def test_the_owner_lists_recorded_preferences_with_their_ids_and_only_the_owner_sees_them(tmp_path):
    owner, phone, store = _setup(tmp_path)
    try:
        owner.json("POST", "/v1/occasions/preference", {"person": "Sam", "preference": "Likes short notes"}, version="1.1")
        assert phone.json("GET", "/v1/occasions/preferences", version="1.1")[0] == 403
        status, listed = owner.json("GET", "/v1/occasions/preferences", version="1.1")
        assert status == 200
        (row,) = listed["preferences"]
        assert row["person"] == "Sam" and row["text"] == "Likes short notes" and row["memory_id"].startswith("mem-")
    finally:
        store.close()


def test_a_held_discard_that_races_a_repair_between_read_and_delete_is_refused(tmp_path):
    from atlas_core import occasions
    from atlas_core.errors import CoreError

    world = World(tmp_path, [])
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    try:
        made = occasions.remember_date(store, "Sam", "birthday", date(2026, 12, 1), yearly=True)
        held = store.correct(made["memory_id"], made["version"], "Birthday of Sam: 2026-12-01 (yearly), edited")  # held, version 2
        real_get = store.get

        def get_then_repair(memory_id):
            item = real_get(memory_id)  # the discard reads the held record ...
            store.correct(memory_id, held["version"], "Birthday of Sam: 2026-12-01 (yearly)")  # ... and the owner repairs it before the delete
            return item

        store.get = get_then_repair
        with pytest.raises(CoreError) as refused:
            occasions.discard_held(store, made["memory_id"])
        assert refused.value.code == "conflict"
        store.get = real_get
        remaining = store.search("", category="commitment", limit=None)["items"]
        assert [item["memory_id"] for item in remaining] == [made["memory_id"]]  # the repaired, valid record is kept
    finally:
        store.close()


def test_a_failed_draft_relink_does_not_undo_or_misreport_a_committed_reschedule(tmp_path, monkeypatch):
    from atlas_core import occasions

    owner, _phone, store = _setup(tmp_path)
    try:
        _, made = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        owner.json("POST", "/v1/occasions/draft", {"memory_id": made["memory_id"], "to": ["sam@example.com"], "subject": "Hi", "body": "Text"}, version="1.1")

        def disk_fails(*_args, **_kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(occasions, "relink_drafts", disk_fails)
        status, moved = owner.json(
            "POST", "/v1/occasions/reschedule", {"memory_id": made["memory_id"], "on": "2026-12-05", "expected_version": made["version"]}, version="1.1"
        )
        assert status == 201 and moved["replaces"] == made["memory_id"]  # the date moved, and the reply says so
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert [row["due_on"] for row in listed["commitments"]] == ["2026-12-05"]
        _, drafts = owner.json("GET", "/v1/occasions/drafts", version="1.1")
        assert [row["link"] for row in drafts["drafts"]] == ["archived"]  # the unrelinked draft is visible, not hidden
    finally:
        store.close()


def test_an_owner_revoked_after_the_route_check_cannot_save_a_date(tmp_path, monkeypatch):
    # R10 finding (UC-024): the route checked owner authority, then the owner was revoked before the write; nothing may be saved.
    owner, _phone, store = _setup(tmp_path)
    try:
        cls = type(owner.api)
        real = cls._active_local_owner
        checks = {"n": 0}

        def revoked_after_first(self, client):
            checks["n"] += 1
            return checks["n"] == 1 and real(self, client)  # the route check passes; every later check (the revocation) fails

        monkeypatch.setattr(cls, "_active_local_owner", revoked_after_first)
        status, _body = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        assert status == 403
        assert store.search("", category="commitment", limit=None)["items"] == []  # the refused request saved nothing
    finally:
        store.close()


def test_an_owner_reply_built_then_revoked_before_delivery_sends_no_bytes(tmp_path, monkeypatch):
    # R10 finding (delivery after withdrawal): the reply was serialized while the owner was active; the owner is revoked before the
    # transport sends it. The delivery check must refuse the stale bytes.
    owner, _phone, store = _setup(tmp_path)
    try:
        owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        reply = owner.call("GET", "/v1/occasions", version="1.1")
        assert reply.status == 200 and b"Sam" in reply.body
        cls = type(owner.api)
        monkeypatch.setattr(cls, "_active_local_owner", lambda self, client: False)  # revoked after serialization, before delivery
        sent = reply.for_delivery()
        assert sent.status == 403 and b"Sam" not in sent.body
    finally:
        store.close()
