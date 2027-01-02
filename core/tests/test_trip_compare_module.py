"""Exact trip-quote maths (atlas_core.trip_compare): no provider, no records."""

import json

import pytest

from atlas_core.errors import CoreError
from atlas_core.trip_compare import compare_trips

A = {"id": "a", "route_minor": 45000, "stay_minor": 48000, "other_minor": 0, "entry": "not_checked", "diet": "reviewed", "access": "concern"}
B = {**A, "id": "b", "route_minor": 40000, "stay_minor": 42000, "other_minor": 1500}
INPUT = {"currency": "EUR", "budget_minor": 90_000, "options": [A, B]}


def test_exact_totals_and_budget_remainders_are_computed_in_code():
    report = compare_trips(json.dumps(INPUT).encode())
    first, second = report["options"]
    assert (first["total_minor"], first["remaining_budget_minor"]) == (93_000, -3000)
    assert (second["total_minor"], second["remaining_budget_minor"]) == (83_500, 6500)
    assert report["lowest_cost_ids"] == ["b"]


def test_a_duplicate_key_is_refused_as_invalid_request():
    raw = b'{"currency": "EUR", "currency": "USD", "budget_minor": 1, "options": []}'
    with pytest.raises(CoreError) as refused:
        compare_trips(raw)
    assert refused.value.code == "invalid_request"


def test_bytes_that_are_not_json_are_refused():
    with pytest.raises(CoreError):
        compare_trips(b"{not json")


def test_an_oversized_request_is_refused_before_parsing():
    with pytest.raises(CoreError):
        compare_trips(b" " * (16_384 + 1))
