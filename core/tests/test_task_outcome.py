"""UC-016: every finished task has one of five outcomes and a concrete next step; nothing is left unnamed."""

import pytest

from atlas_core.task_outcome import OUTCOMES, outcome_of


def test_every_terminal_state_maps_to_one_of_the_five_outcomes_with_a_next_step():
    for state in ("completed", "partially_completed", "failed", "cancelled", "expired"):
        for reason in (None, "none", "denied", "model_unavailable"):
            result = outcome_of(state, reason)
            assert result["outcome"] in OUTCOMES
            assert result["next_step"].strip()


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
