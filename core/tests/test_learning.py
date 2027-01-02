"""Continuous Intelligence workflow learning: explicit feedback, privacy and conservative recommendations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import KEY
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.errors import CoreError
from atlas_core.learning import LearningStore


class Clock:
    def __init__(self):
        self.value = datetime(2026, 12, 29, tzinfo=UTC)

    def __call__(self):
        return self.value

    def advance(self):
        self.value += timedelta(seconds=1)


@pytest.fixture
def store(tmp_path):
    value = LearningStore(tmp_path / "learning.db", "learning-test-key-0000000000000001", Clock())
    yield value
    value.close()


def test_feedback_is_owner_gated_and_rejects_unbounded_or_unknown_values(store):
    with pytest.raises(CoreError, match="forbidden"):
        store.observe("summarise", "brief", "helpful", lambda: False)
    for args in (
        ("Summarise", "brief", "helpful"),
        ("summarise", "brief", "unknown"),
        ("summarise", "x" * 49, "helpful"),
        ("", "brief", "helpful"),
    ):
        with pytest.raises(CoreError, match="invalid_request"):
            store.observe(*args, lambda: True)
    assert store.report() == {"workflows": []}


def test_recommendation_waits_for_two_strategies_and_minimum_evidence(store):
    for _ in range(4):
        store.observe("summarise", "brief", "helpful", lambda: True)
    assert store.recommend("summarise") is None
    for _ in range(4):
        store.observe("summarise", "detailed", "corrected", lambda: True)
    result = store.recommend("summarise")
    assert result is not None
    assert result["recommended_strategy"] == "brief"
    assert result["advisory_only"] is True
    assert result["requires_owner_approval"] is True


def test_recommendation_is_withheld_when_strategies_have_equal_evidence(store):
    for _ in range(4):
        store.observe("summarise", "brief", "helpful", lambda: True)
        store.observe("summarise", "detailed", "helpful", lambda: True)
    assert store.recommend("summarise") is None


def test_abandoned_runs_are_neutral_not_successes(store):
    for _ in range(4):
        store.observe("summarise", "brief", "abandoned", lambda: True)
        store.observe("summarise", "detailed", "helpful", lambda: True)
    result = store.report("summarise")["workflows"][0]["strategies"]
    brief = next(item for item in result if item["strategy"] == "brief")
    assert brief["success_rate"] is None
    assert brief["abandoned"] == 4


def test_report_contains_aggregates_only_and_no_task_content(store):
    store.observe("summarise", "brief", "helpful", lambda: True)
    report = str(store.report())
    assert "private prompt text" not in report
    assert "event_id" not in report
    assert "workflow" in report and "observations" in report


def test_feedback_survives_restart_and_is_stored_without_content(tmp_path):
    path = tmp_path / "learning.db"
    store = LearningStore(path, "learning-test-key-0000000000000001")
    store.observe("email_triage", "group_by_sender", "helpful", lambda: True)
    store.close()
    reopened = LearningStore(path, "learning-test-key-0000000000000001")
    try:
        report = reopened.report("email_triage")
        assert report["workflows"][0]["strategies"][0]["helpful"] == 1
        assert report["workflows"][0]["strategies"][0]["strategy"] == "group_by_sender"
    finally:
        reopened.close()


def test_recommendation_is_not_available_with_insufficient_or_single_strategy_evidence(store):
    for _ in range(20):
        store.observe("email_triage", "group_by_sender", "helpful", lambda: True)
    assert store.recommend("email_triage") is None


class LearningWorld(OpsWorld):
    def __init__(self, tmp):
        super().__init__(tmp, memory_key=KEY + "learning")


@pytest.fixture
def learning_world(tmp_path):
    world = LearningWorld(tmp_path)
    world.build().start()
    yield world
    world.close()


def test_owner_feedback_api_returns_aggregate_report_and_survives_restart(learning_world):
    owner = learning_world.client()
    for _ in range(4):
        owner.record_learning_feedback("email_triage", "group_by_sender", "helpful")
        owner.record_learning_feedback("email_triage", "sort_by_date", "corrected")
    report = owner.learning_report("email_triage")
    assert report["workflows"][0]["workflow"] == "email_triage"
    assert {item["strategy"]: item["observations"] for item in report["workflows"][0]["strategies"]} == {
        "group_by_sender": 4,
        "sort_by_date": 4,
    }
    recommendation = owner.learning_recommendation("email_triage")["recommendation"]
    assert recommendation["recommended_strategy"] == "group_by_sender"
    assert recommendation["advisory_only"] and recommendation["requires_owner_approval"]
    learning_world.close()
    learning_world.cores.clear()
    learning_world.build().start()
    after = learning_world.client().learning_report("email_triage")
    assert after == report


def test_paired_device_cannot_submit_or_read_learning_feedback(learning_world):
    device = learning_world.device()
    with pytest.raises(atlas_client.ClientError) as denied_write:
        device.record_learning_feedback("email_triage", "group_by_sender", "helpful")
    assert denied_write.value.code == "forbidden"
    with pytest.raises(atlas_client.ClientError) as denied_read:
        device.learning_report()
    assert denied_read.value.code == "forbidden"
