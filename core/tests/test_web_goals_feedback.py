"""UC-059, UC-051 and PRD-P05 end to end: the website handler, the signed Core socket, a real Core and a scripted local model, with synthetic data only."""

from __future__ import annotations

import contextlib
import hashlib
import html
import re
import time
from datetime import UTC, datetime, timedelta

import atlas_memory_web
import pytest
from test_web_conversation import CORRECTED, FIRST, OPTIONS, PREFERENCE, Chat

from atlas_core.errors import CoreError
from atlas_core.fact_proposals import MAX_WAITING, QUESTION, FactProposals
from atlas_core.gate import ModelAnswer, ModelUnavailable
from atlas_core.goals import MAX_EARLIER, next_step_question
from atlas_core.mlx_runtime import build_prompt

DEPOSIT = "The Fernhill course deposit of 120.00 euro was paid on 2026-11-02."
GOAL, PAID, ENROL = "Finish the Fernhill pottery course", "Pay the Fernhill course deposit", "Enrol for the Fernhill spring term"
NEW_FACT = "I dislike olives"
FERNHILL_QUESTION = "What is the Fernhill course deposit?"  # answered from the cited document, so its task completes and shows saved facts beside it
FERNHILL_OLD, FERNHILL = "I will pay the Fernhill deposit by cheque", "I will pay the Fernhill deposit by bank transfer"


class Cited(Chat):
    """The chat world with a cited document. The scripted model quotes it, and points at words of the owner's feedback."""

    points_at = NEW_FACT

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        (self.world.docs / "deposit.txt").write_text(DEPOSIT, encoding="utf-8")
        self.reindex()

    def reindex(self):
        index = self.core.indexes["documents"]
        index.scan()
        index.run()

    def _complete(self, model_id, context, max_context, should_stop=lambda: False):
        if "candidate id" in context.question:  # the focus choice: this scripted model does not choose one, so the fixed rule applies
            raise ModelUnavailable("no_model")
        if context.question == QUESTION:
            self.seen.append(context)
            if self.points_at is None:
                raise ModelUnavailable("no_model")
            evidence = context.passages[0]["evidence"]
            return ModelAnswer(self.points_at, ({"evidence": evidence, "quote": self.points_at},))
        paid = next((p for p in context.passages if p["text"].strip() == DEPOSIT), None)
        if "Fernhill" in context.question and paid is not None and context.purpose == "answer":
            self.seen.append(context)
            return ModelAnswer(DEPOSIT, ({"evidence": paid["evidence"], "quote": DEPOSIT},))
        return super()._complete(model_id, context, max_context, should_stop)

    def facts(self):
        return [item["text"] for item in self.world.client().search_memory("")["items"]]

    def goals(self):
        return self.link.fetch("/v1/goals")

    def goal(self):
        return self.goals()["goals"][0]

    def page(self, path):
        status, _, body = self.request("GET", path)
        assert status == 200
        return body

    def post(self, path, form):
        status, _, body = self.request("POST", path, form)
        assert status == 200
        return html.unescape(body)

    def change(self, change, milestone=None, **more):
        goal = self.goal()
        form = {"goal_id": goal["goal_id"], "version": goal["plan_version"], "change": change, **more}
        if milestone:
            form["milestone_id"] = next(m["milestone_id"] for m in goal["milestones"] if m["title"] == milestone)
        return self.post("/goals/change", form)


@pytest.fixture
def world(tmp_path):
    made = Cited(tmp_path)
    yield made
    made.close()


def form_of(page, action):
    """The hidden and text fields of one shown form, as a browser would send them."""
    block = next(part for part in re.findall(r"<form.*?</form>", page, re.S) if f"action='{action}'" in part)
    return {name: html.unescape(value) for name, value in re.findall(r"<input[^>]*? name='(\w+)'[^>]*? value='([^']*)'", block)}


# ---- UC-059: temporary chat ----------------------------------------------------------------------------------------------------------------------
def test_a_temporary_chat_uses_no_saved_fact_saves_none_and_still_shows_its_approved_source(world):
    saved = world.link.post("/v1/memory/remember", {"text": PREFERENCE, "topic": "diet", "category": "preference"})
    _, normal = world.ask(FIRST)
    assert OPTIONS in normal and f"Saved fact: {PREFERENCE}" in normal and world.seen[-1].facts == (PREFERENCE,)
    assert "Give feedback" in normal

    _, page = world.ask(FIRST, temporary="1")
    assert "Chicken pie." in page and PREFERENCE not in page and "Give feedback" not in page
    assert world.seen[-1].facts == () and PREFERENCE not in build_prompt(world.seen[-1])
    for told in ("no saved facts are read or saved", "still kept in Past questions until you delete them", "ends when you end it or start a new chat"):
        assert told in page

    task, page = world.ask(f"{NEW_FACT}. When was the Fernhill deposit paid?", page)  # a new fact, and a question an allowed source answers
    assert world.link.task(task, "")["temporary"] is True and world.seen[-1].facts == ()
    assert "Sources (1)" in page and DEPOSIT in page and "Show source" not in page.split("Sources (1)")[0]
    assert "used_context" not in world.answer(task) or world.answer(task)["used_context"]["facts"] == []
    assert world.facts() == [PREFERENCE]

    # Nothing in the Core accepts a temporary answer as a base for something saved
    citation = {"task_id": task, "citation_index": 0, "expected_version": world.answer(task)["citations"][0]["evidence"]["version_sha256"]}
    assert world.link.post("/v1/memory/remember", {"text": NEW_FACT, "citation": citation}) is None
    assert world.link.post("/v1/memory/propose", {"task_id": task, "feedback": NEW_FACT}) is None
    assert "Nothing was proposed" in world.post("/memory/feedback", {"task": task, "feedback": NEW_FACT})
    world.post("/goals/save", {"text": GOAL, "milestones": PAID})
    goal = world.goal()
    ordinary, _ = world.ask("When was the Fernhill deposit paid?")
    linked = {"goal_id": goal["goal_id"], "expected_version": 1, "change": "link_evidence", "milestone_id": goal["milestones"][0]["milestone_id"]}
    assert world.link.post("/v1/goals/change", {**linked, "citation": citation}) is None
    assert world.link.post("/v1/goals/change", {**linked, "change": "prepared", "task_id": task}) is None
    used = world.page(f"/goals?task={ordinary}")
    assert "Evidence from your question" in used and "<p class='bubble you'>When was the Fernhill deposit paid?</p>" in used and "Link as evidence" in used
    assert "A temporary chat cannot be used as evidence" in world.page(f"/goals?task={task}")
    assert world.goal() == goal and sorted(world.facts()) == [GOAL, PREFERENCE]

    ended = re.search(r"<a href='([^']*)'>End temporary chat</a>", page)[1]
    home = world.page(ended)
    assert "Temporary chat ended. Saved facts are used again." in home and "name='follow_temporary'" not in home
    _, again = world.ask(FIRST, home)
    assert OPTIONS in again and world.seen[-1].facts == (PREFERENCE,) and world.seen[-1].turns == ()
    assert world.answer(world.link.task(world.ask(FIRST)[0], "")["task_id"])["used_context"]["facts"] == [{"memory_id": saved["memory_id"], "version": 1}]


def test_a_temporary_chat_reads_no_source_the_owner_has_not_allowed(world):
    grant = next(g for g in world.link.fetch("/v1/consent")["grants"] if g["source_type"] == "documents" and not g.get("revoked"))
    world.world.client().withdraw(grant["grant_id"])
    task, page = world.ask("When was the Fernhill deposit paid?", temporary="1")
    assert DEPOSIT not in page and world.link.task(task, "")["state"] == "failed" and world.seen == []


# ---- UC-051: goals and milestones ----------------------------------------------------------------------------------------------------------------
def test_a_goal_gets_a_prepared_step_and_its_source_becomes_evidence_for_the_milestone(world):
    page = world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": f"{PAID}\n{ENROL}"})
    assert (
        "Goal saved." in page and "0 of 2 milestones done, 0 with evidence" in page and f"Next: {PAID}" in page and "you gave this goal high priority" in page
    )
    page = world.post("/goals/prepare", form_of(page, "/goals/prepare"))
    task = world.goal()["prepared"]["task_id"]
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            break
        time.sleep(0.02)
    page = world.page("/goals")
    assert "Prepared next step" in page and DEPOSIT in page and "Written by the local model" in page
    assert world.seen[-1].question == next_step_question(world.goal(), world.goal()["prepared"]["milestone_id"])
    assert world.goal()["progress"] == {"done": 0, "total": 2, "with_evidence": 0}  # preparing changed nothing

    goal = world.goal()
    evidence = form_of(page, "/goals/evidence") | {"milestone": f"{goal['goal_id']}|{goal['plan_version']}|{goal['milestones'][0]['milestone_id']}"}
    page = world.post("/goals/evidence", evidence | {"change": "complete"})
    assert "Evidence linked and milestone marked done." in page and "1 of 2 milestones done, 1 with evidence" in page
    assert "Done, with evidence from your sources." in page and f"<q>{DEPOSIT}</q>" in page and f"Next: {ENROL}" in page
    assert "Nothing was linked" in world.post("/goals/evidence", evidence | {"change": "complete"})  # the page was stale
    world.restart()
    assert world.goal()["progress"] == {"done": 1, "total": 2, "with_evidence": 1}

    (world.world.docs / "deposit.txt").write_text("The Fernhill course deposit was returned.", encoding="utf-8")
    world.reindex()
    page = world.page("/goals")
    assert "a linked source has changed or is no longer allowed" in page and "120.00" not in page.split("Prepared next step")[-1].split(GOAL)[-1]
    assert world.goal()["progress"] == {"done": 1, "total": 2, "with_evidence": 0}


def test_correcting_a_completed_milestone_reopens_it_and_drops_its_old_proof_and_prepared_step(world):
    """UC-051, R85 item 5: a completed milestone's wording changes its meaning, so its old evidence and prepared step stop counting until it is reviewed again."""
    today = world.world.clock().date()
    page = world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": f"{PAID}\n{ENROL}"})
    page = world.post("/goals/prepare", form_of(page, "/goals/prepare"))
    task = world.goal()["prepared"]["task_id"]
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            break
        time.sleep(0.02)
    goal = world.goal()
    evidence = form_of(world.page("/goals"), "/goals/evidence") | {
        "milestone": f"{goal['goal_id']}|{goal['plan_version']}|{goal['milestones'][0]['milestone_id']}"
    }
    world.post("/goals/evidence", evidence | {"change": "complete"})
    done = world.goal()
    assert done["progress"] == {"done": 1, "total": 2, "with_evidence": 1} and done["milestones"][0]["proof"] == "evidence"
    assert "prepared" not in done  # completing the milestone its step was built for makes that step stale (UC-051)

    corrected = "Pay the Fernhill course deposit in full"
    assert "Saved." in world.change("edit_milestone", PAID, title=corrected, due=(today + timedelta(days=1)).isoformat())
    after = world.goal()
    item = after["milestones"][0]
    assert (item["title"], item["state"], item["done_at"], item["proof"]) == (corrected, "open", None, "none")
    assert item["evidence"] == [] and "prepared" not in after
    assert after["progress"] == {"done": 0, "total": 2, "with_evidence": 0}
    # R92: the signed listing that carries the prior wording must satisfy the 1.1 contract (earlier_hidden and the earlier entry fields).
    from atlas_core.contracts import validate

    validate("GoalList", world.goals(), "1.1")
    assert item["earlier"][-1]["state"] == "done" and item["earlier"][-1]["evidence_count"] == 1 and item["earlier_hidden"] == 0
    assert item["earlier"][-1]["title"] == PAID and item["earlier"][-1]["state"] == "done" and item["earlier"][-1]["evidence_count"] == 1
    assert world.goals()["focus"]["milestone_id"] == item["milestone_id"]  # back in the owner's plan, so it is chosen again by the same rules
    shown = world.page("/goals")
    assert "Done, with evidence from your sources." not in shown and "You marked this done" not in shown and "Earlier wording" in shown


def test_correcting_an_open_milestone_drops_its_linked_proof_and_prepared_step_and_keeps_the_earlier_wording(world):
    """UC-051, R85 item 5 for open milestones: a changed wording or date makes the linked evidence and the prepared step stale too; the prior version stays in history."""
    today = world.world.clock().date()
    page = world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": f"{PAID}\n{ENROL}"})
    page = world.post("/goals/prepare", form_of(page, "/goals/prepare"))
    task = world.goal()["prepared"]["task_id"]
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            break
        time.sleep(0.02)
    goal = world.goal()
    evidence = form_of(world.page("/goals"), "/goals/evidence") | {
        "milestone": f"{goal['goal_id']}|{goal['plan_version']}|{goal['milestones'][0]['milestone_id']}"
    }
    world.post("/goals/evidence", evidence | {"change": "link_evidence"})
    linked = world.goal()
    assert linked["milestones"][0]["state"] == "open" and len(linked["milestones"][0]["evidence"]) == 1
    assert "prepared" not in linked  # a link made after the step changes what it was built from, so it is stale

    corrected = "Pay the Fernhill course deposit in full"
    assert "Saved." in world.change("edit_milestone", PAID, title=corrected, due=(today + timedelta(days=1)).isoformat())
    after = world.goal()
    item = after["milestones"][0]
    assert (item["title"], item["state"], item["proof"]) == (corrected, "open", "none")
    assert item["evidence"] == [] and "prepared" not in after
    assert item["earlier"][-1]["title"] == PAID and item["earlier"][-1]["state"] == "open" and item["earlier"][-1]["evidence_count"] == 1


def test_older_wording_beyond_the_kept_ten_is_counted_and_said_on_the_goal_page(world):
    world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": PAID})
    current = PAID
    for number in range(12):
        new = f"Pay the Fernhill course deposit, wording {number}"
        assert "Saved." in world.change("edit_milestone", current, title=new)
        current = new
    item = world.goal()["milestones"][0]
    assert len(item["earlier"]) == 10 and item["earlier"][0]["title"] == "Pay the Fernhill course deposit, wording 1"
    assert item["earlier_hidden"] == 2
    assert "2 older entries are not shown" in world.page("/goals")


def test_priority_dates_correction_expiry_and_deletion_stay_with_the_owner(world):
    today = world.world.clock().date()
    world.post("/goals/save", {"text": "Learn the ukulele", "priority": "medium", "milestones": "Buy strings"})
    world.world.clock.advance(1)
    world.post("/goals/save", {"text": GOAL, "priority": "low"})
    found = world.goals()
    assert [goal["text"] for goal in found["goals"]] == ["Learn the ukulele", GOAL] and found["focus"]["reasons"] == ["priority_medium", "next_in_plan"]
    low = found["goals"][1]
    world.post("/goals/change", {"goal_id": low["goal_id"], "version": low["plan_version"], "change": "priority", "priority": "high"})
    assert world.goals()["focus"] == {
        "goal_id": low["goal_id"],
        "reasons": ["priority_high", "no_milestones"],
        "selected_by": "fixed_rule",
        "fallback": "model_unavailable",
    }
    world.change("add_milestone", title=ENROL, due=(today - timedelta(days=1)).isoformat())
    world.change("add_milestone", title=PAID, due=(today + timedelta(days=3)).isoformat())
    assert world.goals()["focus"]["reasons"] == ["priority_high", "overdue"]
    today_page = world.page("/today")
    assert "Your goal" in today_page and f"<a href='/goals'>{ENROL}</a>" in today_page
    assert "Saved." in world.change("edit_milestone", ENROL, title="Enrol for the autumn term", due=(today + timedelta(days=60)).isoformat())
    assert world.goals()["focus"]["reasons"] == ["priority_high", "due_soon"] and "Earlier wording" in world.page("/goals")
    world.change("set_aside", PAID)
    assert world.goal()["progress"]["total"] == 1 and "Set aside (1)" in world.page("/goals")
    # R93: correcting a set-aside milestone keeps its prior state as set_aside, and the signed listing satisfies the 1.1 contract.
    assert "Saved." in world.change("edit_milestone", PAID, title=PAID, due=(today + timedelta(days=90)).isoformat())
    from atlas_core.contracts import validate

    validate("GoalList", world.goals(), "1.1")
    paid = next(m for m in world.goal()["milestones"] if m["title"] == PAID)
    assert paid["state"] == "set_aside" and paid["earlier"][-1]["state"] == "set_aside"
    world.change("reopen", PAID)
    world.change("complete", PAID)
    assert world.goal()["progress"] == {"done": 1, "total": 2, "with_evidence": 0} and "No evidence is linked." in world.page("/goals")
    assert "Nothing changed" in world.post("/goals/change", {"goal_id": low["goal_id"], "version": 1, "change": "priority", "priority": "low"})
    assert "Nothing changed" in world.change("add_milestone", title="Bad date", due="2026-02-31")

    goal = world.goal()
    ids = {"memory_id": goal["goal_id"], "version": goal["text_version"]}
    assert "Correction saved." in world.post("/goals/correct", ids | {"text": "Finish the Fernhill glazing course"})
    assert world.goal()["text"] == "Finish the Fernhill glazing course" and len(world.goal()["milestones"]) == 2
    ids["version"] = 2
    held = world.post("/memory/delete", ids)
    assert "Approve this deletion?" in held and len(world.goals()["goals"]) == 2  # still there until approved
    assert "Deleted." in world.post("/memory/delete/approve", form_of(held, "/memory/delete/approve"))
    kept = world.goals()["goals"]
    assert [item["text"] for item in kept] == ["Learn the ukulele"]
    rows = world.core.memory._conn.execute("SELECT memory_id FROM goal_plans").fetchall()
    assert [row["memory_id"] for row in rows] == [kept[0]["goal_id"]]  # the milestones were erased with the goal
    owner = world.world.client()
    owner.set_memory_expiry(kept[0]["goal_id"], 1, (world.world.clock() + timedelta(seconds=60)).isoformat())
    assert "Expires 2026" in world.page("/goals")
    world.world.clock.advance(120)
    assert world.goals()["goals"] == [] and "No goals yet" in world.page("/goals")
    assert world.core.memory._conn.execute("SELECT count(*) FROM goal_plans").fetchone()[0] == 0


def test_the_prepared_step_question_carries_the_words_of_an_allowed_linked_source(world):
    """UC-051 / UC-058, R85 item 13: the next step is prepared from the owner's permitted evidence, not from the priority alone."""
    page = world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": f"{PAID}\n{ENROL}"})
    page = world.post("/goals/prepare", form_of(page, "/goals/prepare"))
    task = world.goal()["prepared"]["task_id"]
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            break
        time.sleep(0.02)
    goal = world.goal()
    evidence = form_of(world.page("/goals"), "/goals/evidence") | {
        "milestone": f"{goal['goal_id']}|{goal['plan_version']}|{goal['milestones'][0]['milestone_id']}"
    }
    assert "Evidence linked." in world.post("/goals/evidence", evidence | {"change": "link_evidence"})

    seen = len(world.seen)
    world.post("/goals/prepare", form_of(world.page("/goals"), "/goals/prepare"))
    task = world.goal()["prepared"]["task_id"]
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            break
        time.sleep(0.02)
    asked = [context.question for context in world.seen[seen:]]
    assert asked and any(DEPOSIT in question and GOAL[:20] in question for question in asked)
    assert world.goal()["prepared"]["milestone_id"] == goal["milestones"][0]["milestone_id"]


def test_a_source_the_owner_no_longer_allows_is_never_put_in_the_prepared_question(world):
    """UC-051 / UC-058, R85 item 13: linked words of a withdrawn source are not used to prepare anything."""
    page = world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": f"{PAID}\n{ENROL}"})
    page = world.post("/goals/prepare", form_of(page, "/goals/prepare"))
    for _ in range(400):
        if world.link.task(world.goal()["prepared"]["task_id"], "")["state"] == "completed":
            break
        time.sleep(0.02)
    goal = world.goal()
    evidence = form_of(world.page("/goals"), "/goals/evidence") | {
        "milestone": f"{goal['goal_id']}|{goal['plan_version']}|{goal['milestones'][0]['milestone_id']}"
    }
    world.post("/goals/evidence", evidence | {"change": "link_evidence"})
    grant = next(g for g in world.link.fetch("/v1/consent")["grants"] if g["source_type"] == "documents" and not g.get("revoked"))
    world.world.client().withdraw(grant["grant_id"])

    goal = world.goal()
    assert goal["milestones"][0]["evidence"][0]["state"] == "unavailable"
    assert DEPOSIT not in next_step_question(goal, goal["milestones"][0]["milestone_id"])
    seen = len(world.seen)
    world.post("/goals/prepare", form_of(world.page("/goals"), "/goals/prepare"))
    assert all(DEPOSIT not in context.question for context in world.seen[seen:])


# ---- PRD-P05: a fact proposed from feedback ------------------------------------------------------------------------------------------------------
def test_a_fact_from_feedback_is_saved_and_used_only_after_the_owner_accepts(world):
    _, page = world.ask(FIRST)
    sent = form_of(page, "/memory/feedback") | {"feedback": f"Nice, but {NEW_FACT} and it was late."}
    card = world.post("/memory/feedback", sent)
    assert "Remember this?" in card and form_of(card, "/memory/feedback/save")["text"] == NEW_FACT and "The local model chose these words" in card
    assert world.facts() == []
    world.ask("Any more ideas for supper?")
    assert world.seen[-1].facts == ()  # a waiting proposal influences nothing
    assert "Not saved." in world.post("/memory/feedback/decline", form_of(card, "/memory/feedback/decline"))
    accept = form_of(card, "/memory/feedback/save") | {"category": "preference"}
    assert "Nothing was saved" in world.post("/memory/feedback/save", accept) and world.facts() == []  # declined for good

    card = world.post("/memory/feedback", sent)
    accept = form_of(card, "/memory/feedback/save") | {"category": "preference"}
    saved = world.post("/memory/feedback/save", accept)
    assert "Saved." in saved and "You accepted this from your feedback on an answer." in saved
    assert "Nothing was saved" in world.post("/memory/feedback/save", accept) and world.facts() == [NEW_FACT]  # taken once
    world.ask("Any more ideas for supper?")
    assert world.seen[-1].facts == (NEW_FACT,)
    assert not any(NEW_FACT in line or "Nice, but" in line for line in world.world.lines)  # nothing of it is logged


def test_feedback_can_correct_the_fact_the_answer_used_and_the_old_value_stops_being_used(world):
    saved = world.link.post("/v1/memory/remember", {"text": PREFERENCE, "topic": "diet", "category": "preference"})
    other = world.link.post("/v1/memory/remember", {"text": "The bicycle is green", "topic": "bicycle"})
    task, _ = world.ask(FIRST)
    world.points_at = None  # no model: the owner's own words are offered, and said to be so
    card = world.post("/memory/feedback", {"task": task, "feedback": CORRECTED})
    assert "These are your own words" in card and f"Correct: {PREFERENCE}" in card and "Correct: The bicycle" not in card
    accept = form_of(card, "/memory/feedback/save")
    assert "Nothing was saved" in world.post("/memory/feedback/save", accept | {"corrects": other["memory_id"]})  # only a fact that answer used
    assert "Saved." in world.post("/memory/feedback/save", accept | {"corrects": saved["memory_id"]})
    record = next(item for item in world.world.client().search_memory("")["items"] if item["memory_id"] == saved["memory_id"])
    assert (record["text"], record["version"], record["history"][0]["text"]) == (CORRECTED, 2, PREFERENCE)
    _, page = world.ask(FIRST)
    assert "Fish stew." in page and world.seen[-1].facts == (CORRECTED,)


def test_a_proposal_ends_after_thirty_minutes_and_at_a_restart(world):
    task, _ = world.ask(FIRST)
    first = world.link.post("/v1/memory/propose", {"task_id": task, "feedback": NEW_FACT})
    world.world.clock.advance(31 * 60)
    accept = {"decision": "accept", "text": NEW_FACT}
    assert world.link.post("/v1/memory/propose/decide", {"proposal_id": first["proposal_id"], **accept}) is None
    second = world.link.post("/v1/memory/propose", {"task_id": task, "feedback": NEW_FACT})
    world.restart()
    assert world.link.post("/v1/memory/propose/decide", {"proposal_id": second["proposal_id"], **accept}) is None and world.facts() == []


def test_feedback_on_an_answer_whose_fact_was_since_corrected_is_refused_as_stale(world):
    saved = world.link.post("/v1/memory/remember", {"text": PREFERENCE, "topic": "diet", "category": "preference"})
    task, _ = world.ask(FIRST)  # the answer used PREFERENCE at version 1
    assert world.link.post("/v1/memory/correct", {"memory_id": saved["memory_id"], "expected_version": 1, "text": CORRECTED}) is not None
    refused = world.post("/memory/feedback", {"task": task, "feedback": NEW_FACT})
    assert "Remember this?" not in refused and "Nothing was proposed" in refused and "stale" in refused and "ask the question again" in refused
    assert world.facts() == [CORRECTED]  # the owner's newer correction is untouched


def test_a_proposal_cannot_overwrite_a_fact_corrected_after_it_was_proposed(world):
    saved = world.link.post("/v1/memory/remember", {"text": PREFERENCE, "topic": "diet", "category": "preference"})
    task, _ = world.ask(FIRST)
    world.points_at = None
    card = world.post("/memory/feedback", {"task": task, "feedback": CORRECTED})
    accept = form_of(card, "/memory/feedback/save") | {"corrects": saved["memory_id"]}
    assert world.link.post("/v1/memory/correct", {"memory_id": saved["memory_id"], "expected_version": 1, "text": "I am a flexitarian"}) is not None
    assert "Nothing was saved" in world.post("/memory/feedback/save", accept)
    assert world.facts() == ["I am a flexitarian"]


def test_pointed_words_over_the_offered_limit_are_not_clipped_and_the_owners_words_are_offered(world):
    feedback = ("I like tea. " * 150).strip()  # 1799 characters: within the limit, but two overlapping quotes of it join to more than 2000
    with_quotes = FactProposals(
        _Memory(),
        quotes=lambda text, digest, question, current: {"quotes": [text, text[100:]]},
        used_facts=lambda task_id, client: [],
        clock=world.world.clock,
    )
    made = with_quotes.propose("owner", {"task_id": "t", "feedback": feedback}, lambda: True)
    assert made["chosen_by"] == "your_words" and made["text"] == feedback and made["expires_at"]


class _Memory:
    def get(self, memory_id):
        raise AssertionError("no fact is used")


def test_the_question_uses_only_current_linked_words_and_stays_within_the_question_limit():
    """UC-051, R85 item 13: a unit check of the question alone. A withdrawn link carries no words, and a long passage is cut, never sent over the limit."""
    long_words = "The deposit was paid in full. " * 80
    current = {"state": "current", "preview": {"text": long_words, "truncated": False}}
    unavailable = {"state": "unavailable", "source_type": "documents", "linked_at": "2026-12-01T00:00:00+00:00"}
    milestone = {"milestone_id": "m1", "title": PAID, "due": None, "state": "open", "evidence": [current, unavailable]}
    goal = {"text": GOAL, "milestones": [milestone]}
    question = next_step_question(goal, "m1")
    assert "The deposit was paid in full." in question and len(question) <= 500
    lone = next_step_question({"text": GOAL, "milestones": [{**milestone, "evidence": [unavailable]}]}, "m1")
    assert "sources I linked" not in lone and "The deposit" not in lone


def _clock():
    return datetime(2026, 12, 25, 9, 0, tzinfo=UTC)


def _proposals(quotes):
    return FactProposals(_Memory(), quotes=quotes, used_facts=lambda task_id, client: [], clock=_clock)


def test_a_quoted_passage_keeps_its_exact_whitespace_and_the_reason_and_answer_it_came_from():
    """PRD-P05: the local model's quote is offered exactly as the owner wrote it, with the reason and the answer it came from."""
    feedback = "Nice answer.\nI prefer\n  short replies, please."
    made = _proposals(lambda text, digest, question, current: {"quotes": ["I prefer\n  short replies"]}).propose(
        "owner", {"task_id": "task-1", "feedback": feedback}, lambda: True
    )
    assert made["text"] == "I prefer\n  short replies"
    assert (made["chosen_by"], made["reason"], made["from_answer"]) == ("local_model", "model_pointed_at_words", "task-1")


def test_without_a_usable_model_reply_the_reason_is_given_and_the_owners_words_are_offered_exactly():
    feedback = "I prefer\n  short replies."

    def unavailable(text, digest, question, current):
        raise CoreError("model_unavailable")

    made = _proposals(unavailable).propose("owner", {"task_id": "task-1", "feedback": feedback}, lambda: True)
    assert (made["chosen_by"], made["reason"], made["text"]) == ("your_words", "model_unavailable", feedback)
    made = _proposals(lambda text, digest, question, current: {"quotes": ["not in the feedback"]}).propose(
        "owner", {"task_id": "task-1", "feedback": feedback}, lambda: True
    )
    assert (made["chosen_by"], made["reason"], made["text"]) == ("your_words", "no_quote_in_feedback", feedback)


def test_the_pending_proposal_cap_is_disclosed_when_an_older_proposal_is_dropped_to_make_room():
    proposals = _proposals(lambda text, digest, question, current: {"quotes": []})
    first = proposals.propose("owner", {"task_id": "task-1", "feedback": "I like tea."}, lambda: True)
    for number in range(MAX_WAITING - 1):
        made = proposals.propose("owner", {"task_id": "task-1", "feedback": f"I like tea {number}."}, lambda: True)
    assert made["earlier_dropped"] == 0 and made["waiting_limit"] == MAX_WAITING
    made = proposals.propose("owner", {"task_id": "task-1", "feedback": "I like coffee."}, lambda: True)
    assert made["earlier_dropped"] == 1 and made["waiting_limit"] == MAX_WAITING
    with pytest.raises(CoreError) as dropped:
        proposals.settle("owner", {"proposal_id": first["proposal_id"], "decision": "decline"}, lambda: True)
    assert dropped.value.code == "not_found"


def test_the_card_says_why_the_owners_words_are_offered_and_discloses_a_dropped_proposal():
    from atlas_memory_web import _proposal  # the tools path is set when test_web_conversation is imported

    made = {
        "proposal_id": "fact-1",
        "text": "I like tea.",
        "chosen_by": "your_words",
        "reason": "model_unavailable",
        "may_correct": [],
        "expires_at": "2026-12-25T09:30:00+00:00",
        "earlier_dropped": 1,
        "waiting_limit": MAX_WAITING,
    }
    card = _proposal(made, "task-1")
    assert "because the local model is not available right now" in card
    assert f"keeps at most {MAX_WAITING} proposals waiting" in card and "1 earlier proposal was dropped" in card
    quiet = _proposal({**made, "earlier_dropped": 0}, "task-1")
    assert "dropped" not in quiet


# ---- PRD-P05 (25 Dec 2026): provenance, retention disclosure, and later answers after expiry or deletion -------------------------------------
def _accept_from_feedback(world, text=NEW_FACT, topic=None):
    task, page = world.ask(FIRST)
    card = world.post("/memory/feedback", form_of(page, "/memory/feedback") | {"feedback": f"Noted: {text}."})
    accept = form_of(card, "/memory/feedback/save") | {"category": "preference", **({"topic": topic} if topic else {})}
    saved = world.post("/memory/feedback/save", accept)
    assert "Saved." in saved
    return task, saved


def test_an_accepted_feedback_fact_records_the_answer_it_came_from_in_its_provenance(world):
    task, saved = _accept_from_feedback(world)
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == NEW_FACT)
    assert record["provenance"] == {"kind": "owner_statement", "from_feedback": True, "from_answer": task, "reason": "model_pointed_at_words"}
    assert "You accepted this from your feedback on an answer." in saved and f"Answer: {task}." in saved


def test_the_proposal_card_says_how_long_an_accepted_fact_is_kept_and_that_later_answers_may_use_it(world):
    _, page = world.ask(FIRST)
    card = world.post("/memory/feedback", form_of(page, "/memory/feedback") | {"feedback": f"Noted: {NEW_FACT}."})
    assert "kept until you delete it or it expires" in card and "later answers may use it" in card


def test_an_accepted_feedback_fact_survives_a_restart_and_still_shapes_the_next_answer(world):
    _accept_from_feedback(world)
    world.restart()
    world.ask("Any more ideas for supper?")
    assert world.facts() == [NEW_FACT] and world.seen[-1].facts == (NEW_FACT,)


def test_an_accepted_feedback_fact_stops_shaping_answers_once_it_expires(world):
    _accept_from_feedback(world)
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == NEW_FACT)
    expires = (world.world.clock.now + timedelta(hours=1)).isoformat()
    assert world.link.post("/v1/memory/expiry", {"memory_id": record["memory_id"], "expected_version": record["version"], "expires_at": expires}) is not None
    world.world.clock.advance(2 * 3600)
    world.ask("Any more ideas for supper?")
    assert world.seen[-1].facts == () and world.facts() == []


def test_an_accepted_feedback_fact_stops_shaping_answers_once_it_is_deleted_with_approval(world):
    _accept_from_feedback(world)
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == NEW_FACT)
    body = {"memory_ids": [record["memory_id"]]}
    held = world.link.post("/v1/memory/delete", body)
    assert held is not None and "approval_id" in held
    world.link.post("/v1/actions/approve", {"approval_id": held["approval_id"]})
    assert world.link.post("/v1/memory/delete", {**body, "approval_id": held["approval_id"]}) is not None
    world.ask("Any more ideas for supper?")
    assert world.seen[-1].facts == () and world.facts() == []


# ---- UC-051 goal workspace, package 3: stale proof, prepared steps, source opening and restart ----------------------------------------------------
def _prepare_and_link(world):
    """Link the passage an ordinary answer cites as the first milestone's evidence, then prepare that milestone's next step from the same deposit source. The link
    comes first: a link made after the step would make it stale (UC-051). Returns the cited answer's task."""
    world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": f"{PAID}\n{ENROL}"})
    cited, _ = world.ask("When was the Fernhill deposit paid?")
    goal = world.goal()
    evidence = form_of(world.page(f"/goals?task={cited}"), "/goals/evidence") | {
        "milestone": f"{goal['goal_id']}|{goal['plan_version']}|{goal['milestones'][0]['milestone_id']}"
    }
    assert "Evidence linked." in world.post("/goals/evidence", evidence | {"change": "link_evidence"})
    world.post("/goals/prepare", form_of(world.page("/goals"), "/goals/prepare"))
    task = world.goal()["prepared"]["task_id"]
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            break
        time.sleep(0.02)
    return cited


def _source_changed(world):
    (world.world.docs / "deposit.txt").write_text("The Fernhill course deposit was returned.", encoding="utf-8")
    world.reindex()


def test_a_changed_source_hides_the_prepared_step_built_from_it_at_once(world):
    """UC-051 package 3: a changed source version invalidates the prepared step built from it, before the owner changes anything else."""
    _prepare_and_link(world)
    assert world.goal()["prepared"]["milestone_id"] == world.goal()["milestones"][0]["milestone_id"]
    _source_changed(world)
    assert "prepared" not in world.goal()
    page = world.page("/goals")
    assert "Prepared next step" not in page and "Prepare the next step" in page


def test_a_changed_source_leaves_no_proof_in_set_aside_history_and_reopening_does_not_revive_it(world):
    """UC-051 package 3: stale proof of a set-aside milestone is invalidated by the next change to the goal; reopening it shows no proof."""
    _prepare_and_link(world)
    assert "Saved." in world.change("set_aside", PAID)
    _source_changed(world)
    assert "Saved." in world.change("priority", priority="low")
    aside = world.goal()["milestones"][0]
    assert aside["state"] == "set_aside" and aside["evidence"] == []
    assert "prepared" not in world.goal()
    assert "Saved." in world.change("reopen", PAID)
    reopened = world.goal()["milestones"][0]
    assert (reopened["state"], reopened["evidence"], reopened["proof"]) == ("open", [], "none")


def test_linked_evidence_opens_the_actual_source_it_came_from_and_the_listing_stays_1_1(world):
    """UC-051 package 3: a current link shows its source; the source opened is the passage that was linked, read through the signed Core."""
    task = _prepare_and_link(world)
    link = world.goal()["milestones"][0]["evidence"][0]
    assert link["state"] == "current" and link["source"] == {"task_id": task, "citation_index": 0}
    from atlas_core.contracts import validate

    validate("GoalList", world.goals(), "1.1")
    assert f"/source?task={task}&amp;n=0" in world.page("/goals")
    status, _, body = world.request("GET", f"/source?task={task}&n=0")
    assert status == 200 and DEPOSIT in html.unescape(body)


def test_the_plan_wording_omission_count_and_set_aside_survive_a_restart_and_undo_brings_a_milestone_back(world):
    world.post("/goals/save", {"text": GOAL, "priority": "high", "milestones": PAID})
    current = PAID
    for number in range(12):
        new = f"Pay the Fernhill course deposit, wording {number}"
        assert "Saved." in world.change("edit_milestone", current, title=new)
        current = new
    assert "Saved." in world.change("set_aside", current)
    world.restart()
    item = world.goal()["milestones"][0]
    assert (item["state"], item["title"], item["earlier_hidden"], len(item["earlier"])) == ("set_aside", current, 2, 10)
    shown = world.page("/goals")
    assert "Set aside (1)" in shown and "2 older entries are not shown" in shown
    assert "Saved." in world.change("reopen", current)
    assert world.goal()["milestones"][0]["state"] == "open" and world.goal()["progress"]["total"] == 1


# ---- PRD-P05 (25 Dec 2026, R95): signed responses checked against 1.1, durable reason and correcting provenance, exact text, Why used -------------
def test_the_signed_proposal_outcome_list_and_history_responses_match_the_1_1_definitions(world):
    """Every signed response of the ordinary flow is checked against its 1.1 definition: the proposal, the saved outcome, the list and the history."""
    world.core.api._check = True
    world.link.post("/v1/memory/remember", {"text": PREFERENCE, "topic": "diet", "category": "preference"})  # the earlier value a correction keeps
    task, _ = _accept_from_feedback(world)  # proposal and outcome; the saved fact carries the answer it came from
    listed = world.world.client().search_memory("")  # the list, checked on the signed route
    assert next(item for item in listed["items"] if item["text"] == NEW_FACT)["provenance"]["from_answer"] == task
    corrected_from, _ = world.ask(FIRST)
    world.points_at = None
    card = world.post("/memory/feedback", {"task": corrected_from, "feedback": CORRECTED})
    assert "Remember this?" in card
    assert "Saved." in world.post("/memory/feedback/save", form_of(card, "/memory/feedback/save") | {"corrects": _memory_id(world, PREFERENCE)})
    corrected = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == CORRECTED)  # the history, checked too
    assert corrected["history"][0]["text"] == PREFERENCE and corrected["provenance"]["from_answer"] == corrected_from


def _asked(world, question):
    """A finished question over the owner's documents, the kind whose saved facts are shown beside its answer (as in test_web_memory)."""
    body = {
        "objective": question,
        "source_scope": ["documents"],
        "budget": {"max_seconds": 60, "max_retries": 0},
        "idempotency_key": hashlib.sha256(question.encode()).hexdigest()[:32],
    }
    task = world.link.post("/v1/tasks", body)
    with contextlib.suppress(CoreError):  # the started Core's own worker may already have taken this task
        world.core.service.run(task["task_id"])
    for _ in range(200):
        if world.link.task(task["task_id"], "")["state"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    return task["task_id"]


def _memory_id(world, text):
    return next(item["memory_id"] for item in world.world.client().search_memory("")["items"] if item["text"] == text)


def test_the_accepted_reason_and_the_correcting_answers_provenance_are_kept_with_the_earlier_value(world):
    """The reason the proposal was offered and the answer a correction came from are stored, and the earlier value keeps its own provenance."""
    task, _ = _accept_from_feedback(world)  # the local model pointed at the owner's words
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == NEW_FACT)
    assert record["provenance"] == {"kind": "owner_statement", "from_feedback": True, "from_answer": task, "reason": "model_pointed_at_words"}
    world.points_at = None  # no model: the owner's own words are offered, with the reason
    later, page = world.ask("Any more ideas for supper?")
    assert NEW_FACT in page and world.seen[-1].facts == (NEW_FACT,)
    card = world.post("/memory/feedback", {"task": later, "feedback": CORRECTED})
    world.post("/memory/feedback/save", form_of(card, "/memory/feedback/save") | {"corrects": record["memory_id"]})
    fixed = next(item for item in world.world.client().search_memory("")["items"] if item["memory_id"] == record["memory_id"])
    assert fixed["provenance"] == {"kind": "owner_correction", "from_feedback": True, "from_answer": later, "reason": "model_unavailable"}
    assert fixed["history"][0]["provenance"] == {"kind": "owner_statement", "from_feedback": True, "from_answer": task, "reason": "model_pointed_at_words"}


def test_the_owners_words_are_kept_exactly_and_never_silently_trimmed_or_collapsed(world):
    """Inside the words, spacing is kept exactly as the owner wrote it. Spaces at the start or end are refused with a reason, never trimmed away."""
    world.points_at = None
    task, _ = world.ask(FIRST)
    card = world.post("/memory/feedback", {"task": task, "feedback": "I  dislike   olives."})
    assert form_of(card, "/memory/feedback/save")["text"] == "I  dislike   olives."
    assert "Saved." in world.post("/memory/feedback/save", form_of(card, "/memory/feedback/save") | {"category": "preference"})
    assert world.facts() == ["I  dislike   olives."]
    refused = world.post("/memory/feedback", {"task": task, "feedback": " I like tea. "})
    assert "Nothing was sent" in refused and "start or end" in refused
    assert "I like tea" not in html.unescape(world.page("/memory"))


def test_the_core_refuses_an_offered_text_with_spaces_at_its_ends_and_keeps_the_proposal_waiting():
    proposals = _proposals(lambda text, digest, question, current: {"quotes": []})
    with pytest.raises(CoreError) as refused:
        proposals.propose("owner", {"task_id": "task-1", "feedback": " I like tea. "}, lambda: True)
    assert refused.value.code == "invalid_request"
    made = proposals.propose("owner", {"task_id": "task-1", "feedback": "I like tea."}, lambda: True)
    with pytest.raises(CoreError) as bad:
        proposals.settle("owner", {"proposal_id": made["proposal_id"], "decision": "accept", "text": " I like tea."}, lambda: True)
    assert bad.value.code == "invalid_request"
    assert proposals.settle("owner", {"proposal_id": made["proposal_id"], "decision": "decline"}, lambda: True) == {"status": "declined"}


def test_why_used_shows_the_real_provenance_of_a_fact_the_answer_used(world):
    task, _ = _accept_from_feedback(world, text=FERNHILL, topic="Fernhill course deposit")
    shown = atlas_memory_web.saved_facts(world.link, _asked(world, FERNHILL_QUESTION))
    assert "Your saved facts about this" in shown and FERNHILL in shown
    assert "You accepted this from your feedback on an answer." in shown and f"Answer: {task}." in shown


def test_why_used_does_not_say_a_fact_was_changed_when_the_earlier_value_is_not_in_the_list(world, monkeypatch):
    """A correction whose earlier value the capped lookup does not return is shown as corrected, with the earlier value said to be not shown here. Never as unchanged or deleted."""
    world.link.post("/v1/memory/remember", {"text": FERNHILL_OLD, "topic": "Fernhill course deposit", "category": "commitment"})
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == FERNHILL_OLD)
    world.link.post("/v1/memory/correct", {"memory_id": record["memory_id"], "expected_version": record["version"], "text": FERNHILL})
    monkeypatch.setattr("atlas_memory_web._find", lambda post, memory_id: None)
    page = atlas_memory_web.saved_facts(world.link, _asked(world, FERNHILL_QUESTION))
    assert "Your correction" in page and "Earlier value is not shown here" in page
    assert "Earlier value: " not in page and "deleted" not in page.lower()


# ---- PRD-P05 (25 Dec 2026, R101 item 2): the saved answer's own Why used section, through the ordinary route ----------------------------------------------
def _why_used_section(page):
    return re.search(r"<details><summary>Why used.*?</details>", page, re.S).group(0)


def test_the_saved_answers_why_used_names_the_feedback_fact_with_its_provenance_and_answer(world):
    task, _ = _accept_from_feedback(world, text=FERNHILL, topic="Fernhill course deposit")
    _, page = world.ask(FERNHILL_QUESTION)
    section = _why_used_section(page)
    assert FERNHILL in section and "version 1" in section
    assert "accepted from your feedback on an answer" in section and "your own statement" not in section
    assert f"<a href='/home?task={task}'>{task}</a>" in section


def test_the_saved_answers_why_used_says_a_correction_changed_the_fact_and_shows_the_version_it_used(world):
    world.link.post("/v1/memory/remember", {"text": FERNHILL_OLD, "topic": "Fernhill course deposit", "category": "commitment"})
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == FERNHILL_OLD)
    task, page = world.ask(FERNHILL_QUESTION)
    assert f"Saved fact: {FERNHILL_OLD}" in _why_used_section(page) and "version 1, your own statement" in _why_used_section(page)
    world.link.post("/v1/memory/correct", {"memory_id": record["memory_id"], "expected_version": record["version"], "text": FERNHILL})
    section = _why_used_section(world.page(f"/home?task={task}"))
    assert f"Saved fact: {FERNHILL_OLD}" in section and "Changed since: now version 2." in section
    assert f"Saved fact: {FERNHILL}" not in section and "could not" not in section and "no longer saved" not in section


def test_the_saved_answers_why_used_names_a_correction_from_feedback_as_a_correction(world):
    world.link.post("/v1/memory/remember", {"text": FERNHILL_OLD, "topic": "Fernhill course deposit", "category": "commitment"})
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == FERNHILL_OLD)
    world.points_at = None  # no model: the owner's own words are offered, as a correction of the value the answer used
    task, _ = world.ask(FERNHILL_QUESTION)
    card = world.post("/memory/feedback", {"task": task, "feedback": FERNHILL})
    assert "Saved." in world.post("/memory/feedback/save", form_of(card, "/memory/feedback/save") | {"corrects": record["memory_id"]})
    _, page = world.ask("What is the Fernhill course deposit, please?")
    section = _why_used_section(page)
    assert f"Saved fact: {FERNHILL}" in section and "corrected from your feedback on an answer" in section
    assert "is no longer saved" not in section and "Changed since" not in section


def test_the_saved_answers_why_used_says_a_fact_that_cannot_be_checked_is_unavailable_not_changed(world, monkeypatch):
    world.link.post("/v1/memory/remember", {"text": FERNHILL_OLD, "topic": "Fernhill course deposit", "category": "commitment"})
    task, _ = world.ask(FERNHILL_QUESTION)
    answered = world.link.post
    monkeypatch.setattr(world.link, "post", lambda path, body=None: None if path == atlas_memory_web.SEARCH else answered(path, body))
    section = _why_used_section(world.page(f"/home?task={task}"))
    assert "cannot be checked right now" in section and "Nothing is known about whether it changed." in section
    assert "Changed since" not in section and "no longer saved" not in section and FERNHILL_OLD not in section


def test_the_saved_answers_why_used_says_a_deleted_fact_is_no_longer_saved_not_unavailable(world):
    world.link.post("/v1/memory/remember", {"text": FERNHILL_OLD, "topic": "Fernhill course deposit", "category": "commitment"})
    record = next(item for item in world.world.client().search_memory("")["items"] if item["text"] == FERNHILL_OLD)
    task, _ = world.ask(FERNHILL_QUESTION)
    body = {"memory_ids": [record["memory_id"]]}
    held = world.link.post("/v1/memory/delete", body)
    world.link.post("/v1/actions/approve", {"approval_id": held["approval_id"]})
    assert world.link.post("/v1/memory/delete", {**body, "approval_id": held["approval_id"]}) is not None
    section = _why_used_section(world.page(f"/home?task={task}"))
    assert "is no longer saved" in section and "cannot be checked" not in section and FERNHILL_OLD not in section


# ---- UC-051 R105: the prepared step is bound to the exact question and goal text it was asked with, and a refused basis says why ---------------------
LONG_BASE = "Finish the Fernhill pottery course by the spring term, one small step at a time and without rushing any of the steps"
LONG_A, LONG_B = LONG_BASE + " (version A)", LONG_BASE + " (version B)"  # the same first 99 characters: the next-step question shortens both to one text


def _completed(world, task):
    for _ in range(400):
        if world.link.task(task, "")["state"] == "completed":
            return
        time.sleep(0.02)
    raise AssertionError("the question did not complete")


def _prepare_via_route(world, goal, milestone_id, task, text_version=None):
    body = {
        "goal_id": goal["goal_id"],
        "expected_version": goal["plan_version"],
        "text_version": goal["text_version"] if text_version is None else text_version,
        "change": "prepared",
        "task_id": task,
        "milestone_id": milestone_id,
    }
    return world.link.post("/v1/goals/change", body)


def test_a_prepared_step_is_bound_to_the_exact_question_and_goal_text_it_was_asked_with(world):
    world.post("/goals/save", {"text": LONG_A, "milestones": PAID})
    goal = world.goal()
    milestone_id = goal["milestones"][0]["milestone_id"]
    task, _ = world.ask(next_step_question(goal, milestone_id))  # exactly the question Atlas builds now
    assert _prepare_via_route(world, goal, milestone_id, task) is not None
    assert world.goal()["prepared"]["task_id"] == task
    assert "Prepared next step" in world.page("/goals")


def test_a_shortened_question_is_refused_as_the_prepared_step(world):
    world.post("/goals/save", {"text": LONG_A, "milestones": PAID})
    goal = world.goal()
    milestone_id = goal["milestones"][0]["milestone_id"]
    question = next_step_question(goal, milestone_id)
    task, _ = world.ask(question[:-25])  # the same opening, cut short: not the question Atlas builds
    assert _prepare_via_route(world, goal, milestone_id, task) is None
    assert "prepared" not in world.goal()


def test_a_question_built_from_an_earlier_goal_text_is_refused_after_the_text_changes_beyond_the_shortened_words(world):
    """The two wordings read the same in the next-step question, so only the exact text version tells them apart. A step asked from version 1 is refused once
    the goal is version 2, and the same question is accepted again only from the current version."""
    world.post("/goals/save", {"text": LONG_A, "milestones": PAID})
    before = world.goal()
    milestone_id = before["milestones"][0]["milestone_id"]
    task, _ = world.ask(next_step_question(before, milestone_id))
    assert world.link.post("/v1/memory/correct", {"memory_id": before["goal_id"], "expected_version": before["text_version"], "text": LONG_B}) is not None
    current = world.goal()
    assert current["text_version"] == before["text_version"] + 1
    assert next_step_question(current, milestone_id) == next_step_question(before, milestone_id)  # identical shortened question

    assert _prepare_via_route(world, current, milestone_id, task, text_version=before["text_version"]) is None
    assert "prepared" not in world.goal()

    fresh, _ = world.ask(next_step_question(current, milestone_id))
    assert _prepare_via_route(world, current, milestone_id, fresh) is not None
    assert world.goal()["prepared"]["task_id"] == fresh


def test_a_result_whose_prepared_basis_has_left_the_kept_history_is_refused_and_never_relabelled_as_matching(world):
    world.post("/goals/save", {"text": LONG_A, "milestones": PAID})
    goal = world.goal()
    milestone_id = goal["milestones"][0]["milestone_id"]
    first, _ = world.ask(next_step_question(goal, milestone_id))
    assert _prepare_via_route(world, goal, milestone_id, first) is not None
    _completed(world, first)
    citation = {"task_id": first, "citation_index": 0, "expected_version": world.answer(first)["citations"][0]["evidence"]["version_sha256"]}

    last = first
    for step in range(MAX_EARLIER + 1):  # each priority change retires the step; more than the kept history pushes the first one out
        goal = world.goal()
        assert (
            world.link.post(
                "/v1/goals/change",
                {"goal_id": goal["goal_id"], "expected_version": goal["plan_version"], "change": "priority", "priority": "low" if step % 2 else "high"},
            )
            is not None
        )
        goal = world.goal()
        last, _ = world.ask(next_step_question(goal, milestone_id))
        assert _prepare_via_route(world, goal, milestone_id, last) is not None
        _completed(world, last)
    assert world.goal()["prepared"]["task_id"] == last

    goal = world.goal()
    assert (
        world.link.post(
            "/v1/goals/change",
            {
                "goal_id": goal["goal_id"],
                "expected_version": goal["plan_version"],
                "change": "link_evidence",
                "milestone_id": milestone_id,
                "citation": citation,
            },
        )
        is None
    )
    assert world.goal()["progress"]["with_evidence"] == 0
    assert world.goal()["prepared"]["task_id"] == last  # the current step is unchanged by the refusal

    latest = {"task_id": last, "citation_index": 0, "expected_version": world.answer(last)["citations"][0]["evidence"]["version_sha256"]}
    assert (
        world.link.post(
            "/v1/goals/change",
            {"goal_id": goal["goal_id"], "expected_version": goal["plan_version"], "change": "link_evidence", "milestone_id": milestone_id, "citation": latest},
        )
        is not None
    )
    assert [link["state"] for link in world.goal()["milestones"][0]["evidence"]] == ["current"]


def test_an_unavailable_evidence_link_says_which_source_it_was_and_what_to_do(world):
    _prepare_and_link(world)
    _source_changed(world)
    page = world.page("/goals")
    assert "Unavailable: the documents source linked on " in page and "has changed or is no longer allowed" in page
    assert "Remove this link, then link the passage again from its current answer." in page
