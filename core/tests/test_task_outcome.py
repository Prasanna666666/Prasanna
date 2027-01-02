"""UC-016: every finished task has one of five outcomes and a concrete next step; nothing is left unnamed."""

import pytest

from atlas_core.task_outcome import NEXT_STEP_TEXT, NEXT_STEPS, OUTCOMES, outcome_of


def test_every_terminal_state_maps_to_one_of_the_five_outcomes_with_a_next_step():
    for state in ("completed", "partially_completed", "failed", "cancelled", "expired"):
        for reason in (None, "none", "denied", "model_unavailable"):
            result = outcome_of(state, reason)
            assert result["outcome"] in OUTCOMES
            assert result["next_step"] in NEXT_STEPS


def test_completed_and_partial_and_failed_states_keep_their_meaning_without_a_reason():
    assert outcome_of("completed")["outcome"] == "completed"
    assert outcome_of("partially_completed")["outcome"] == "partial"
    assert outcome_of("failed")["outcome"] == "failed"


def test_a_denied_or_unavailable_reason_names_the_blocker_even_when_the_task_stopped_as_failed():
    assert outcome_of("failed", "denied")["outcome"] == "blocked"
    assert outcome_of("failed", "source_denied")["outcome"] == "blocked"
    assert outcome_of("failed", "model_unavailable")["outcome"] == "unavailable"


def test_a_completed_task_is_never_downgraded_by_a_reason():
    assert outcome_of("completed", "denied")["outcome"] == "completed"


def test_an_unknown_state_is_refused_not_guessed():
    with pytest.raises(ValueError, match="not_a_terminal_state"):
        outcome_of("running")


def test_under_1_1_a_finished_task_carries_its_outcome_and_validates_and_1_0_is_unchanged():
    from atlas_core.contracts import validate
    from atlas_core.service import task_outcome_record

    record = {"task_id": "task-00000001", "state": "failed", "terminal_reason": "denied", "created_at": "2026-12-20T09:00:00+00:00", "updated_at": "2026-12-20T09:00:00+00:00",
              "deadline": "2026-12-21T09:00:00+00:00", "attempt": 1, "cancel_requested": False, "source_scope": [], "budget": {"max_seconds": 60, "max_retries": 0}, "idempotency_key": "key-00000001",
              "checkpoint_step": "none", "policy_decision": {"decision": "deny", "policy_version": "2026-11-20.1", "reason_code": "no_grant", "permitted_source_types": [], "denied": []}}  # fmt: skip
    served = task_outcome_record(record, "1.1")
    assert served["outcome"] == "blocked" and served["next_step"] == "regrant_source"
    validate("TaskRecord", served, "1.1")
    assert task_outcome_record(record, "1.0") == record
    running = {**record, "state": "running", "terminal_reason": "none"}
    assert "outcome" not in task_outcome_record(running, "1.1")


def test_every_next_step_code_has_one_owner_facing_sentence():  # UC-016: the owner is told the concrete next step in words
    assert set(NEXT_STEP_TEXT) == set(NEXT_STEPS)
    assert all(sentence.strip() for sentence in NEXT_STEP_TEXT.values())
