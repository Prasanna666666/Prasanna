"""Signed local trip comparisons never treat unknown costs as zero or check real vendors."""

import json

import pytest
from conftest import World
from test_api import Harness

PATH = "/v1/travel/compare"
A = {"id": "a", "route_minor": 45000, "stay_minor": 48000, "other_minor": 0, "entry": "not_checked", "diet": "reviewed", "access": "concern"}
B = {**A, "id": "b", "route_minor": 40000, "stay_minor": 42000, "other_minor": 1500}
INPUT = {"currency": "EUR", "budget_minor": 90_000, "options": [A, B]}


def test_signed_owner_compares_exact_complete_quotes_and_paired_clients_cannot(tmp_path):
    world = World(tmp_path, [])
    owner = Harness(world)
    status, report = owner.json("POST", PATH, INPUT, version="1.1")
    assert status == 200 and report["status"] == "supplied_quotes_only"
    first, second = report["options"]
    assert (first["total_minor"], first["remaining_budget_minor"]) == (93_000, -3000)
    assert (second["total_minor"], second["remaining_budget_minor"]) == (83_500, 6500)
    assert (first["entry"], first["diet"], first["access"]) == ("not_checked", "reviewed", "concern")
    assert report["lowest_cost_ids"] == ["b"]
    assert owner.json("POST", PATH, INPUT, version="1.1", sign=False)[0] == 401
    assert Harness(world, owner=False).json("POST", PATH, INPUT, version="1.1")[0] == 403
    assert owner.json("POST", PATH, INPUT, version="1.0")[0] == 404
    assert world.store.conversations() == [] and "93000" not in repr(world.lines)


def test_missing_cost_prevents_a_winner_and_ties_are_explicit(tmp_path):
    owner = Harness(World(tmp_path, []))
    _, result = owner.json("POST", PATH, {**INPUT, "options": [A, {**B, "stay_minor": None}]}, version="1.1")
    assert result["options"][1]["missing"] == ["stay_minor"]
    assert result["options"][1]["total_minor"] is None and result["options"][1]["remaining_budget_minor"] is None
    assert result["lowest_cost_ids"] == []
    _, tied = owner.json("POST", PATH, {**INPUT, "budget_minor": None, "options": [A, {**A, "id": "b"}]}, version="1.1")
    assert tied["lowest_cost_ids"] == ["a", "b"] and all(row["remaining_budget_minor"] is None for row in tied["options"])


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps({**INPUT, "options": [A, A]}).encode(),
        json.dumps({**INPUT, "options": [A, {**B, "currency": "GBP"}]}).encode(),
        json.dumps({**INPUT, "options": [A, {**B, "route_minor": True}]}).encode(),
        json.dumps({**INPUT, "options": [A, {**B, "route_minor": -1}]}).encode(),
        json.dumps({**INPUT, "options": [A, {**B, "route_minor": 2.0}]}).encode(),
        json.dumps({**INPUT, "options": [A, {**B, "entry": "verified_by_provider"}]}).encode(),
        json.dumps(INPUT).replace('"EUR",', '"EUR", "currency":"USD",').encode(),
        b" " * 16_385,
    ],
)
def test_invalid_quote_sets_are_refused(tmp_path, raw):
    owner = Harness(World(tmp_path, []))
    response = owner.call("POST", PATH, raw, version="1.1")
    assert response.status == 400


def test_cancellation_loss_is_compared_separately_and_only_when_all_are_known(tmp_path):
    owner = Harness(World(tmp_path, []))
    body = {
        **INPUT,
        "cancel_on": "2027-02-20",
        "options": [
            {**A, "nonrefundable_minor": 0},
            {**B, "nonrefundable_minor": 4500},
        ],
    }
    code, result = owner.json("POST", PATH, body, version="1.1")
    assert code == 200 and result["cancel_on"] == "2027-02-20"
    assert result["lowest_cost_ids"] == ["b"] and result["lowest_cancellation_loss_ids"] == ["a"]
    assert [row["refund_minor"] for row in result["options"]] == [93000, 79000]
    code, partial = owner.json("POST", PATH, {**body, "options": [body["options"][0], B]}, version="1.1")
    assert code == 200 and partial["lowest_cancellation_loss_ids"] == []
    assert partial["options"][1]["refund_minor"] is None


@pytest.mark.parametrize("changes", [{"nonrefundable_minor": 999_999}, {"nonrefundable_minor": False}, {"stay_minor": None}])
def test_cancellation_figure_requires_an_exact_complete_total(tmp_path, changes):
    owner = Harness(World(tmp_path, []))
    quote = {**A, "nonrefundable_minor": 500, **changes}
    assert owner.json("POST", PATH, {**INPUT, "cancel_on": "2027-02-20", "options": [quote, B]}, version="1.1")[0] == 400
    assert owner.json("POST", PATH, {**INPUT, "options": [quote, B]}, version="1.1")[0] == 400
