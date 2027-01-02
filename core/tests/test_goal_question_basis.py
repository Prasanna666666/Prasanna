"""UC-051: a prepared next step is bound to the exact revision its question was asked from, and a result whose basis was retired stays refused after a restart.

Synthetic data and the scripted model from test_goal_focus_binding.py only.

* A question asked at one plan revision cannot be recorded as the prepared step after the plan has moved on (a link, a change or a new milestone), even when
  the owner's text version is unchanged and the question text is still valid. The Core refuses it and keeps the current step.
* A prepared step retired by a later change keeps its basis in the kept history. After a restart its result is refused when linked, and the current step
  is unaffected. A result whose basis is still current links after the restart.
"""

from __future__ import annotations

import pytest
from test_goal_focus_binding import PAID, Chooser

from atlas_core.goals import next_step_question


@pytest.fixture
def world(tmp_path):
    made = Chooser(tmp_path)
    yield made
    made.close()


def _save(world, milestones=(PAID,)):
    return world.save(milestones=milestones, priority="high")


def test_a_question_asked_before_a_link_is_refused_as_the_prepared_step_after_the_plan_moved(world):
    """The question was built at plan version N. A passage is linked after that, so the plan is at N+1. Recording the N question at N must be refused, and
    the goal keeps no prepared step."""
    _save(world)
    before = world.goal()
    milestone_id = before["milestones"][0]["milestone_id"]
    stale_task, _ = world.ask(next_step_question(before, milestone_id))
    citation = world.cite()
    current = world.goal()
    assert (
        world.link.post(
            "/v1/goals/change",
            {
                "goal_id": current["goal_id"],
                "expected_version": current["plan_version"],
                "change": "link_evidence",
                "milestone_id": milestone_id,
                "citation": citation,
            },
        )
        is not None
    )
    assert world.goal()["plan_version"] == before["plan_version"] + 1

    refused = world.link.post(
        "/v1/goals/change",
        {
            "goal_id": before["goal_id"],
            "expected_version": before["plan_version"],  # the revision the owner's question was asked from
            "text_version": before["text_version"],
            "change": "prepared",
            "task_id": stale_task,
            "milestone_id": milestone_id,
        },
    )
    assert refused is None
    assert "prepared" not in world.goal()


def test_a_prepared_result_whose_basis_was_retired_stays_refused_after_a_restart_and_the_current_step_still_links(world):
    _save(world)
    goal = world.goal()
    milestone_id = goal["milestones"][0]["milestone_id"]
    retired = world.prepare(goal, milestone_id)
    assert world.change(world.goal(), change="priority", priority="low") is not None  # retires the step: its basis is no longer current
    assert "prepared" not in world.goal()

    current = world.prepare(world.goal(), milestone_id)
    world.restart()

    goal = world.goal()
    old_citation = {
        "task_id": retired,
        "citation_index": 0,
        "expected_version": world.answer(retired)["citations"][0]["evidence"]["version_sha256"],
    }
    assert (
        world.link.post(
            "/v1/goals/change",
            {
                "goal_id": goal["goal_id"],
                "expected_version": goal["plan_version"],
                "change": "link_evidence",
                "milestone_id": milestone_id,
                "citation": old_citation,
            },
        )
        is None
    )
    assert world.goal()["progress"]["with_evidence"] == 0
    assert world.goal()["prepared"]["task_id"] == current

    new_citation = {
        "task_id": current,
        "citation_index": 0,
        "expected_version": world.answer(current)["citations"][0]["evidence"]["version_sha256"],
    }
    linked = world.link.post(
        "/v1/goals/change",
        {
            "goal_id": goal["goal_id"],
            "expected_version": goal["plan_version"],
            "change": "link_evidence",
            "milestone_id": milestone_id,
            "citation": new_citation,
        },
    )
    assert linked is not None
    assert [link["state"] for link in world.goal()["milestones"][0]["evidence"]] == ["current"]


def test_a_question_asked_before_a_priority_change_is_refused_as_the_prepared_step_after_the_priority_moved(world):
    """The question was asked while the goal was high priority. The owner then changes the priority to low. The question's text names the priority it was
    asked with, so recording it at the new revision (correct version and text version) is refused, and no prepared step is kept. A question asked after the
    change is accepted."""
    _save(world)
    before = world.goal()
    milestone_id = before["milestones"][0]["milestone_id"]
    stale_task, _ = world.ask(next_step_question(before, milestone_id))
    assert world.change(before, change="priority", priority="low") is not None
    current = world.goal()
    assert current["priority"] == "low" and current["plan_version"] == before["plan_version"] + 1

    refused = world.link.post(
        "/v1/goals/change",
        {
            "goal_id": current["goal_id"],
            "expected_version": current["plan_version"],
            "text_version": current["text_version"],
            "change": "prepared",
            "task_id": stale_task,
            "milestone_id": milestone_id,
        },
    )
    assert refused is None
    assert "prepared" not in world.goal()

    fresh = world.prepare(current, milestone_id)
    assert world.goal()["prepared"]["task_id"] == fresh


def test_a_question_asked_at_high_is_refused_after_the_priority_went_low_and_back_to_high(world):
    """The question names "high priority", so its text is the same after high, low and high again. It was asked before the priority was last set, so it is
    stale and refused. A question asked after the last change is accepted."""
    _save(world)
    before = world.goal()
    milestone_id = before["milestones"][0]["milestone_id"]
    stale_task, _ = world.ask(next_step_question(before, milestone_id))
    world.world.clock.advance(60)
    assert world.change(before, change="priority", priority="low") is not None
    low = world.goal()
    world.world.clock.advance(60)
    assert world.change(low, change="priority", priority="high") is not None
    current = world.goal()
    assert current["priority"] == "high" and current["plan_version"] == before["plan_version"] + 2
    assert next_step_question(current, milestone_id) == next_step_question(before, milestone_id)

    refused = world.link.post(
        "/v1/goals/change",
        {
            "goal_id": current["goal_id"],
            "expected_version": current["plan_version"],
            "text_version": current["text_version"],
            "change": "prepared",
            "task_id": stale_task,
            "milestone_id": milestone_id,
        },
    )
    assert refused is None
    assert "prepared" not in world.goal()

    world.world.clock.advance(60)
    fresh = world.prepare(world.goal(), milestone_id)
    assert world.goal()["prepared"]["task_id"] == fresh
