"""UC-051 end to end through the signed goal endpoints, with synthetic data and a scripted local model.

* The local model chooses the one place to act next from the owner's evidence (a closed set of candidate ids it must quote exactly). When its answer is missing,
  unknown or unavailable, the fixed rule chooses, and the reply says so with the reason. Both paths are tested with a scripted model.
* A prepared next step is bound to the goal text version, the plan revision and every linked evidence version. Any link, unlink, completion, reopening, wording or
  date change, priority change, new milestone, goal text correction or source change makes it stale, and no stale step is shown as current.
* Every GoalList reply is validated against the API 1.1 contract.
"""

from __future__ import annotations

import pytest
from test_web_goals_feedback import ENROL, GOAL, PAID, Cited

from atlas_core.contracts import validate
from atlas_core.gate import ModelAnswer, ModelUnavailable
from atlas_core.goals import next_step_question

FOCUS_MARKER = "candidate id"  # the focus question names the closed set; no other question does


class Chooser(Cited):
    """The scripted local model answers the focus question with `choice`: a candidate id, "text" (no quote), "unknown" (a quote that is not a candidate) or
    "unavailable". Every other question is answered as before."""

    choice: str | None = None

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.focus_asked = []

    def _complete(self, model_id, context, max_context, should_stop=lambda: False):
        if FOCUS_MARKER in context.question:
            self.focus_asked.append(context)
            if self.choice == "unavailable":
                raise ModelUnavailable("no_model")
            if self.choice in (None, "text"):
                return ModelAnswer("The first step looks right to me.")
            if self.choice == "unknown":
                passage = context.passages[0]
                return ModelAnswer("ms-0000000000000000", ({"evidence": passage["evidence"], "quote": "ms-0000000000000000"},))
            passage = next(p for p in context.passages if self.choice in p["text"])
            return ModelAnswer(self.choice, ({"evidence": passage["evidence"], "quote": self.choice},))
        return super()._complete(model_id, context, max_context, should_stop)

    def listing(self):
        found = self.link.fetch("/v1/goals")
        validate("GoalList", found, "1.1")
        return found

    def goal(self):
        return self.listing()["goals"][0]

    def save(self, milestones=(PAID, ENROL), priority="high"):
        body = {"text": GOAL, "priority": priority, "milestones": [{"title": title} for title in milestones]}
        saved = self.link.post("/v1/goals/save", body)
        assert saved is not None and saved["goal_id"]
        return self.goal()

    def change(self, goal, **fields):
        body = {"goal_id": goal["goal_id"], "expected_version": goal["plan_version"], **fields}
        return self.link.post("/v1/goals/change", body)

    def cite(self):
        task, _ = self.ask("When was the Fernhill deposit paid?")
        version = self.answer(task)["citations"][0]["evidence"]["version_sha256"]
        return {"task_id": task, "citation_index": 0, "expected_version": version}

    def prepare(self, goal, milestone_id):
        task, _ = self.ask(next_step_question(goal, milestone_id))  # the question Atlas itself builds for this milestone
        assert self.change(goal, change="prepared", task_id=task, milestone_id=milestone_id, text_version=goal["text_version"]) is not None
        assert self.goal()["prepared"]["task_id"] == task
        return task


@pytest.fixture
def world(tmp_path):
    made = Chooser(tmp_path)
    yield made
    made.close()


def ids(goal):
    return [item["milestone_id"] for item in goal["milestones"]]


# ---- the local model chooses the focus; the fixed rule is the labelled fallback --------------------------------------------------------------------
def test_the_local_model_chooses_the_focus_from_the_evidence_and_says_so(world):
    goal = world.save()
    second = ids(goal)[1]
    world.choice = second  # the fixed rule would pick the first milestone (the next in the plan)
    world.focus_asked.clear()  # the saving listing above asked the model too

    focus = world.listing()["focus"]
    assert focus == {"goal_id": goal["goal_id"], "milestone_id": second, "reasons": ["model_chosen"], "selected_by": "local_model"}
    assert "fallback" not in focus and len(world.focus_asked) == 1
    assert "the local model chose it from your evidence" in world.page("/goals")

    world.listing()  # the same candidates: the answer is not asked again
    assert len(world.focus_asked) == 1


@pytest.mark.parametrize("choice", ["text", "unknown"])
def test_an_invalid_model_answer_falls_back_to_the_fixed_rule_and_says_why(world, choice):
    goal = world.save()
    first, _ = ids(goal)
    world.choice = choice

    focus = world.listing()["focus"]
    assert focus == {
        "goal_id": goal["goal_id"],
        "milestone_id": first,
        "reasons": ["priority_high", "next_in_plan"],
        "selected_by": "fixed_rule",
        "fallback": "invalid_choice",
    }
    assert "Chosen because you gave this goal high priority and it is the next open milestone" in world.page("/goals")


def test_an_unavailable_model_falls_back_to_the_fixed_rule_and_says_why(world):
    goal = world.save()
    world.choice = "unavailable"
    focus = world.listing()["focus"]
    assert focus["selected_by"] == "fixed_rule" and focus["fallback"] == "model_unavailable"
    assert focus["milestone_id"] == ids(goal)[0]


def test_too_many_open_milestones_are_not_sent_to_the_model_and_the_fixed_rule_says_so(world):
    goal = world.save(milestones=[f"Step number {number} of the course" for number in range(1, 10)])
    focus = world.listing()["focus"]
    assert focus["selected_by"] == "fixed_rule" and focus["fallback"] == "too_many_candidates"
    assert focus["milestone_id"] == ids(goal)[0] and world.focus_asked == []


def test_a_candidate_list_longer_than_the_focus_limit_is_not_sent_to_the_model_and_the_fixed_rule_says_so(world, monkeypatch):
    goal = world.save()
    monkeypatch.setattr("atlas_core.goals.FOCUS_TEXT_LIMIT", 20)  # the real limit is 1,400 characters: a shorter one makes the same branch reachable here
    world.choice = goal["goal_id"]
    world.focus_asked.clear()  # the saving listing above asked the model too
    focus = world.listing()["focus"]
    assert focus["selected_by"] == "fixed_rule" and focus["fallback"] == "too_long"
    assert focus["milestone_id"] == ids(goal)[0] and world.focus_asked == []


def test_a_goal_without_milestones_is_a_candidate_the_model_can_choose(world):
    goal = world.save(milestones=())
    world.choice = goal["goal_id"]
    focus = world.listing()["focus"]
    assert focus == {"goal_id": goal["goal_id"], "reasons": ["model_chosen"], "selected_by": "local_model"}


# ---- a prepared step is bound to what it was built from ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "change",
    ["link", "unlink", "complete", "reopen", "edit", "set_aside", "priority", "add_milestone", "goal_text", "source"],
)
def test_any_change_the_step_was_built_from_makes_it_stale_and_hides_it(world, change):
    goal = world.save()
    first = ids(goal)[0]
    if change in ("unlink", "source"):  # the step is built on linked proof, which is then removed or its source changes
        world.change(goal, change="link_evidence", milestone_id=first, citation=world.cite())
    if change == "reopen":  # the step is built on a completed milestone, which is then reopened
        world.change(goal, change="complete", milestone_id=first)
    world.prepare(world.goal(), first)

    goal = world.goal()
    if change == "link":
        assert world.change(goal, change="link_evidence", milestone_id=first, citation=world.cite()) is not None
    elif change == "unlink":
        assert world.change(goal, change="unlink_evidence", milestone_id=first, evidence_index=0) is not None
    elif change in ("complete", "reopen"):
        assert world.change(goal, change="complete" if change == "complete" else "reopen", milestone_id=first) is not None
    elif change == "edit":
        assert world.change(goal, change="edit_milestone", milestone_id=first, title="Pay the deposit in full", due="2026-12-31") is not None
    elif change == "set_aside":
        assert world.change(goal, change="set_aside", milestone_id=first) is not None
    elif change == "priority":
        assert world.change(goal, change="priority", priority="low") is not None
    elif change == "add_milestone":
        assert world.change(goal, change="add_milestone", title="Something new") is not None
    elif change == "goal_text":
        corrected = world.link.post("/v1/memory/correct", {"memory_id": goal["goal_id"], "expected_version": goal["text_version"], "text": GOAL + " this year"})
        assert corrected is not None
    else:
        world.world.docs.joinpath("deposit.txt").write_text("The Fernhill course deposit was returned.", encoding="utf-8")
        world.reindex()

    after = world.goal()
    assert "prepared" not in after
    assert "Prepared next step" not in world.page("/goals")


# ---- UC-051 basis binding: a prepared question is this goal's own, a linked result keeps its basis, and the focus key is the whole revision ------------
def test_a_question_about_something_else_is_refused_as_the_prepared_step(world):
    goal = world.save()
    task, _ = world.ask("When was the Fernhill deposit paid?")  # an ordinary question, but not this goal's next step
    assert world.change(goal, change="prepared", task_id=task, milestone_id=ids(goal)[0]) is None
    assert "prepared" not in world.goal()


def test_a_result_prepared_for_one_milestone_cannot_be_linked_to_another(world):
    goal = world.save()
    first, second = ids(goal)
    task = world.prepare(goal, first)
    citation = {"task_id": task, "citation_index": 0, "expected_version": world.answer(task)["citations"][0]["evidence"]["version_sha256"]}
    assert world.change(world.goal(), change="link_evidence", milestone_id=second, citation=citation) is None
    assert world.goal()["progress"]["with_evidence"] == 0


def test_a_result_whose_basis_has_changed_is_refused_when_linked_and_the_goal_is_unchanged(world):
    goal = world.save()
    first = ids(goal)[0]
    task = world.prepare(goal, first)
    citation = {"task_id": task, "citation_index": 0, "expected_version": world.answer(task)["citations"][0]["evidence"]["version_sha256"]}
    assert world.change(world.goal(), change="priority", priority="low") is not None  # the basis of the step changes
    assert world.change(world.goal(), change="link_evidence", milestone_id=first, citation=citation) is None
    assert world.goal()["progress"]["with_evidence"] == 0


def test_a_result_with_its_own_basis_links_and_the_focus_is_asked_again_when_the_plan_changes_beyond_the_preview(world):
    long_a, long_b = "Enrol for the Fernhill spring term, option A", "Enrol for the Fernhill spring term, option B"
    goal = world.save(milestones=(long_a, long_b))
    first, second = ids(goal)
    world.choice = first
    world.listing()  # the first answer for this revision
    world.focus_asked.clear()
    world.listing()
    assert len(world.focus_asked) == 0  # the same revision: the answer is kept

    assert world.change(world.goal(), change="edit_milestone", milestone_id=second, title=long_b + " in the morning") is not None
    world.focus_asked.clear()
    assert world.listing()["focus"]["milestone_id"] == first
    assert len(world.focus_asked) == 1  # the change is past the shortened line the model reads, and the key still sees it


def test_a_linked_evidence_revision_changes_the_focus_revision_and_stops_counting_as_proof(world):
    goal = world.save()
    first, second = ids(goal)
    world.change(goal, change="link_evidence", milestone_id=first, citation=world.cite())
    world.choice = second
    world.focus_asked.clear()
    assert world.listing()["focus"]["milestone_id"] == second and len(world.focus_asked) == 1

    world.world.docs.joinpath("deposit.txt").write_text("The Fernhill course deposit was returned.", encoding="utf-8")
    world.reindex()
    world.focus_asked.clear()
    listed = world.listing()
    assert len(world.focus_asked) == 1  # the linked evidence's version changed: the focus is chosen again from the new revision
    assert listed["goals"][0]["milestones"][0]["evidence"][0]["state"] == "unavailable"
    assert listed["goals"][0]["progress"]["with_evidence"] == 0
