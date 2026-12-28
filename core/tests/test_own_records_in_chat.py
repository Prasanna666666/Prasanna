"""A question can be asked of what the owner wrote into Atlas: trips, events, promises, notes and projects (CHAT-01, SRC-07)."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from test_app import KEY, World

from atlas_core.gate import _CONTEXT_MINT, ModelContext
from atlas_core.mail import parse
from atlas_core.mlx_runtime import build_prompt
from atlas_core.records import LOCAL_EDIT_DOMAINS, Record
from atlas_core.recordstore import OwnRecords, RecordStore, StoredRecords


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    made.extra = {"edits_key": KEY + "e", "search_own_records": True}
    yield made
    made.close()


def _wait(check):
    for _ in range(400):
        if check():
            return True
        time.sleep(0.02)
    return False


def _texts(core, query, source):
    return [row["snippet"] if "snippet" in row else str(row) for row in core.service.library_search(query, [source])["results"]]


def test_a_trip_and_a_project_the_owner_saved_are_found_and_follow_their_edits(world):
    core = world.build()
    core.edits.create(
        Record("trip-1", "travel", "2027-01-21", "Lisbon weekend", {"starts": "2027-01-21T08:00:00+00:00", "destination": "Lisbon"}), origin="owner"
    )
    core.edits.create(Record("proj-1", "projects", "2027-02-01", "Paint the hallway", {"status": "open", "due_on": "2027-02-01"}), origin="owner")
    core.start()
    world.enable(core, "calendar", "notes")
    assert _wait(lambda: "Lisbon" in " ".join(_texts(core, "trip", "calendar")))
    assert _wait(lambda: "hallway" in " ".join(_texts(core, "project", "notes")))
    core.edits.delete("trip-1", 1, origin="owner")
    core.source_watch.look_now("calendar")
    assert _wait(lambda: not _texts(core, "trip", "calendar"))


def test_nothing_is_read_before_the_owner_allows_it_and_withdrawing_empties_it(world):
    core = world.build()
    core.edits.create(Record("trip-1", "travel", "2027-01-21", "Lisbon weekend", {"starts": "2027-01-21T08:00:00+00:00"}), origin="owner")
    core.start()
    time.sleep(0.3)
    assert core.indexes["calendar"].coverage()["total"] == 0
    world.enable(core, "calendar")
    assert _wait(lambda: core.indexes["calendar"].coverage()["total"] == 1)
    core.designation.withdraw("calendar", "request-withdraw-1")
    assert core.indexes["calendar"].coverage()["total"] == 0
    assert core.edits.get("trip-1").record.title == "Lisbon weekend"  # the owner's own record stays: only the search copy is gone


def test_the_model_is_told_the_date():
    prompt = build_prompt(ModelContext("What is next?", (), False, "permit", _CONTEXT_MINT, today="Monday 28 December 2026"))
    assert "\nTODAY: Monday 28 December 2026\n" in prompt


def _domain_store(tmp_path, domain):
    store = RecordStore(tmp_path / f"{domain}.db", KEY + domain, frozenset({domain}), lambda: datetime.now(UTC))
    return store, StoredRecords(store, domain)


def _all(source):
    return {item.message_id: source.read(item.message_id) for item in source.list_page(None, 100).items}


def test_every_kind_of_thing_the_owner_keeps_is_readable(tmp_path):
    store = RecordStore(tmp_path / "edits.db", KEY + "e", LOCAL_EDIT_DOMAINS, lambda: datetime.now(UTC))
    try:
        fields = {
            "calendar": {"starts": "2027-01-21T08:00:00+00:00"},
            "travel": {"starts": "2027-01-21T08:00:00+00:00"},
            "commitments": {"person": "Synthetic Sam", "status": "open"},
            "notes": {"text": "The gate code is on the blue card"},
            "projects": {"status": "open"},
            "inventory": {"location": "attic"},
            "admin": {"status": "open"},
            "contacts": {"name": "Synthetic Dentist", "phone": "000"},
            "groceries": {"status": "needed"},
        }
        assert set(fields) == LOCAL_EDIT_DOMAINS  # a new kind of record must be given to the chat too
        for domain, held in fields.items():
            store.create(Record(f"{domain}-1", domain, "2027-01-21", f"Synthetic {domain}", held), origin="owner")
        store.save_household("week", 0, {"meals": {"2027-01-04:dinner": {"recipe": "Lentil curry", "eaten": False}}}, lambda: True)
        found = {**_all(OwnRecords(lambda: store, "calendar")), **_all(OwnRecords(lambda: store, "notes"))}
        assert {f"{domain}-1" for domain in fields} <= set(found) and "Lentil curry" in found["workspace-week-1"]["body"]
        assert all(parse(message, allow_unknown_date=True) for message in found.values())  # each is a message the index takes
    finally:
        store.close()


def test_the_medication_log_the_health_plan_and_the_portfolio_are_readable(tmp_path):
    health, source = _domain_store(tmp_path, "health")
    money, funds = _domain_store(tmp_path, "finance")
    try:
        allow = lambda commit: (commit(), True)[1]  # noqa: E731
        health.wellness_plan({"revision": 0, "meals": "Fish twice a week", "fitness": "Swim on Monday"}, allow)
        money.change_saved_portfolio(0, b"name,units\nSynthetic Index Fund,12", allow)
        plan, holdings = _all(source), _all(funds)
        assert "Swim on Monday" in plan["wellness-plan-1"]["body"] and "Synthetic Index Fund" in holdings["portfolio-1"]["body"]
        assert all(parse(message, allow_unknown_date=True) for message in [*plan.values(), *holdings.values()])
    finally:
        health.close()
        money.close()
