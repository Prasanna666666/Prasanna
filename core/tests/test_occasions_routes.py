"""UC-024 owner routes: record dates and preferences, list open commitments, close one-offs. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, date, datetime  # noqa: F401

from conftest import KEY, World
from test_api import Harness

from atlas_core.memory import MemoryStore
from atlas_core.service import OccasionsAdapter


def _setup(tmp_path):
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    owner.api._memory = phone.api._memory = store
    owner.api._occasions = phone.api._occasions = OccasionsAdapter(store, lambda: world.clock().date())
    return owner, phone, store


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
        status, closed = owner.json("POST", "/v1/occasions/done", {"memory_id": once["memory_id"]}, version="1.1")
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
