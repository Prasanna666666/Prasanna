"""UC-051: the evidence revision is part of what a prepared step is built from, also when the question and the model's candidate line are shortened.

A second linked source can change past the characters that fit in the question or the candidate line. Synthetic passages and a scripted model only."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from atlas_core.errors import CoreError
from atlas_core.goals import GoalBook, next_step_question
from atlas_core.memory import MemoryStore

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
TASKS = ("task-a", "task-b")
LONG = "The synthetic first note says the course starts in spring. " * 6  # longer than the question and the candidate line can hold


class Sources:
    """Two synthetic sources with a current version each, their linked passages, a scripted model and the owner's questions."""

    def __init__(self, tmp_path):
        self.versions = {"src-1": "a" * 64, "src-2": "b" * 64}
        self.words = {"src-1": LONG, "src-2": "The synthetic second note."}
        self.questions: dict[str, str] = {}
        self.asked: list[str] = []
        self.book = GoalBook(
            MemoryStore(tmp_path / "memory.db", "k" * 64, clock=lambda: NOW),
            citation=self.citation,
            binding=lambda source: ("grant", self.versions[source]),
            preview=lambda evidence: {"text": self.words[evidence["source_id"]], "truncated": False, "location": {}},
            own_task=lambda task, client: (self.questions[task], NOW.isoformat()),
            clock=lambda: NOW,
            today=lambda: date(2026, 12, 26),
            focus_quotes=self.choose,
        )

    def citation(self, task_id, index, version):
        source = f"src-{index + 1}"
        return {"evidence": {"source_id": source, "version_sha256": self.versions[source], "source_type": "documents"}}, "grant"

    def choose(self, text, digest, question, owner_active):
        self.asked.append(text)
        return {"quotes": [text.split(" | ")[0]]}

    def change(self, goal, **fields):
        return self.book.change({"goal_id": goal["goal_id"], "expected_version": goal["plan_version"], **fields}, "owner", lambda: True)

    def linked_goal(self):
        goal = self.book.create({"text": "Synthetic goal", "milestones": [{"title": "Synthetic step"}]}, lambda: True)
        step = goal["milestones"][0]["milestone_id"]
        for index, task in enumerate(TASKS):
            goal = self.change(goal, change="link_evidence", milestone_id=step, citation={"task_id": task, "citation_index": index, "expected_version": "v"})
        return goal, step

    def ask(self, goal, step, task="task-next"):
        self.questions[task] = next_step_question(goal, step)
        return task


@pytest.fixture
def sources(tmp_path):
    return Sources(tmp_path)


def _commit(sources, goal, step, task):
    return sources.change(goal, change="prepared", task_id=task, milestone_id=step, text_version=goal["text_version"])


def test_a_linked_source_that_changed_after_the_question_refuses_the_step_and_it_stays_refused(sources):
    goal, step = sources.linked_goal()
    task = sources.ask(goal, step)
    sources.versions["src-2"] = "c" * 64  # past the words the question holds: the question itself would still match
    now = sources.book.goal(goal["goal_id"])
    assert next_step_question(now, step) == sources.questions[task]
    with pytest.raises(CoreError) as refused:
        _commit(sources, goal, step, task)
    assert refused.value.code == "conflict"
    assert "prepared" not in sources.book.goal(goal["goal_id"])
    with pytest.raises(CoreError) as linked:  # the refused step is never accepted later as an ordinary answer
        sources.change(
            sources.book.goal(goal["goal_id"]),
            change="link_evidence",
            milestone_id=step,
            citation={"task_id": task, "citation_index": 0, "expected_version": "v"},
        )
    assert linked.value.code == "conflict"


def test_a_prepared_result_is_refused_once_a_linked_source_it_was_built_from_has_changed(sources):
    goal, step = sources.linked_goal()
    task = sources.ask(goal, step)
    goal = _commit(sources, goal, step, task)
    assert goal["prepared"]["task_id"] == task
    sources.versions["src-2"] = "c" * 64
    assert "prepared" not in sources.book.goal(goal["goal_id"])
    with pytest.raises(CoreError) as refused:
        sources.change(
            sources.book.goal(goal["goal_id"]), change="complete", milestone_id=step, citation={"task_id": task, "citation_index": 0, "expected_version": "v"}
        )
    assert refused.value.code == "conflict"


def test_the_focus_is_asked_again_when_a_linked_source_changes_past_the_shortened_candidate_line(sources):
    sources.linked_goal()
    sources.asked.clear()
    sources.book.listing()
    first = list(sources.asked)
    sources.book.listing()
    assert sources.asked == first  # the same revision: the answer is kept
    sources.asked.clear()
    sources.versions["src-2"] = "c" * 64
    sources.book.listing()
    assert len(sources.asked) == 1 and sources.asked[0] == (first or sources.asked)[0]  # the model reads the same short line, and is still asked again
