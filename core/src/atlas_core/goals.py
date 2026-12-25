"""UC-051: the owner's goals, their milestones and what proves each one.

A goal is a governed memory of category `goal`, so it is corrected, expired and deleted by the same rules as every other saved fact. This module keeps the plan
beside it: a priority the owner can change, milestones with an optional date, and links from a milestone to the exact cited passage that shows progress.

* **Counts and dates are code.** Progress is a count of milestones; overdue and due soon come from the calendar date. No model writes a number here.
* **Evidence stays bound.** A link holds the passage's exact place and source version. When the source changes or its permission ends the link says so and shows no
  text, and the milestone no longer counts as shown by evidence. The owner's own "done" stays.
* **Nothing is erased here except stale proof.** A source whose version changed or stopped being allowed invalidates the proof linked to it, including in set-aside
  history, and any prepared step built from it. A milestone can be set aside and brought back; its earlier wording is kept. Deleting a goal needs the owner's approval, as for any memory.
* **The next step is prepared, not taken.** Atlas picks the milestone by fixed rules and the local model answers one ordinary question about it. The owner decides
  what to do with the answer.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from .errors import CoreError
from .memory import FIRST_PRINTABLE, SourceBinding

PRIORITIES = ("high", "medium", "low")
MAX_GOALS = 200
MAX_MILESTONES = 50
MAX_EVIDENCE = 10
MAX_EARLIER = 10
MAX_TITLE = 200
DUE_SOON_DAYS = 7
QUESTION_GOAL, QUESTION_MILESTONE, QUESTION_DONE = 100, 120, 40  # characters of each part of the prepared question
QUESTION_LIMIT = 500  # the chat's limit for one question: a longer question is refused, never cut
QUESTION_EVIDENCE = 160  # characters of the owner's linked source words that may be put in the question


class GoalMemory(Protocol):
    def search(self, query: str = "", source_id: str | None = None, *, category: str | None = None, limit: int | None = 200) -> dict[str, Any]: ...
    def get(self, memory_id: str) -> dict[str, Any]: ...
    def goal_plan(self, memory_id: str) -> tuple[int, dict[str, Any]]: ...
    def save_goal_plan(self, memory_id: str, expected_version: int, plan: dict[str, Any], *, owner_active: Callable[[], bool]) -> int: ...
    def remember(self, text: str, *, expires_at: str | None = None, category: str | None = None, owner_active: Callable[[], bool]) -> dict[str, Any]: ...


def _title(text: str) -> str:
    clean = text.strip()
    if not clean or len(clean) > MAX_TITLE or any(ord(char) < FIRST_PRINTABLE for char in clean):
        raise CoreError("invalid_request")
    return clean


def _due(text: str | None) -> str | None:
    if text is None:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise CoreError("invalid_request") from None


def _new_milestone(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "milestone_id": "ms-" + secrets.token_hex(8),
        "title": _title(item["title"]),
        "due": _due(item.get("due")),
        "state": "open",
        "done_at": None,
        "evidence": [],
        "earlier": [],
        "earlier_hidden": 0,
    }


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def next_step_question(goal: dict[str, Any], milestone_id: str | None) -> str:
    """The ordinary question Atlas asks the local model to prepare a next step. It uses the owner's own words from this goal and the passages the owner has
    linked to the milestone while their source is still allowed and unchanged. A link whose source is no longer allowed is never used."""
    chosen = next((item for item in goal["milestones"] if item["milestone_id"] == milestone_id), None)
    done = [_short(item["title"], QUESTION_DONE) for item in goal["milestones"] if item["state"] == "done"][-2:]
    about = f"my goal: {_short(goal['text'], QUESTION_GOAL)}."
    if chosen is None:
        return f"Using my records, what should the first milestone be for {about}"
    due = f" It is due {chosen['due']}." if chosen["due"] else ""
    finished = f" Already done: {'; '.join(done)}." if done else ""
    text = f"Using my records, what is the next step to finish “{_short(chosen['title'], QUESTION_MILESTONE)}”? It is a milestone of {about}{due}{finished}"
    lead, tail = " The sources I linked to it say: “", "”."
    words = " ".join(link["preview"]["text"] for link in chosen["evidence"] if link["state"] == "current")
    room = min(QUESTION_EVIDENCE, QUESTION_LIMIT - len(text) - len(lead) - len(tail))
    return f"{text}{lead}{_short(words, room)}{tail}" if words and room > 1 else text


class GoalBook:
    def __init__(
        self,
        memory: GoalMemory,
        *,
        citation: Callable[[str, int, str], tuple[dict[str, Any], str]],
        binding: Callable[[str], SourceBinding | None],
        preview: Callable[[dict[str, Any]], dict[str, Any]],
        own_task: Callable[[str, str], None],
        clock: Callable[[], datetime],
        today: Callable[[], date],
    ) -> None:
        self._memory, self._citation, self._binding, self._preview = memory, citation, binding, preview
        self._own_task, self._clock, self._today = own_task, clock, today

    # -- reading ---------------------------------------------------------------------------------------------------------------------------------
    def _current(self, link: dict[str, Any]) -> bool:
        """A link still stands only while its source is allowed under the same grant and its version has not changed."""
        evidence = link["evidence"]
        return self._binding(evidence["source_id"]) == (link["grant"], evidence["version_sha256"])

    def _evidence(self, link: dict[str, Any]) -> dict[str, Any]:
        """One link as the owner may see it now: its passage, and the answer it came from, only while the same grant and the same source version still stand."""
        evidence = link["evidence"]
        out = {"state": "unavailable", "source_type": evidence["source_type"], "linked_at": link["linked_at"]}
        if not self._current(link):
            return out
        try:
            preview = self._preview(evidence)
        except CoreError:
            return out
        source = {"task_id": link["task_id"], "citation_index": link["citation_index"]} if "task_id" in link else {}
        return {**out, "state": "current", "preview": preview, **({"source": source} if source else {})}

    def _prepared_valid(self, plan: dict[str, Any]) -> bool:
        """A prepared step is valid only while its milestone is open or done and its linked sources still stand; it is built from them."""
        prepared = plan.get("prepared")
        if prepared is None or "milestone_id" not in prepared:
            return prepared is not None
        item = next((found for found in plan.get("milestones", []) if found["milestone_id"] == prepared["milestone_id"]), None)
        return item is not None and item["state"] != "set_aside" and all(self._current(link) for link in item["evidence"])

    def _invalidate(self, plan: dict[str, Any]) -> None:
        """Run before every change: stale proof of a set-aside milestone is dropped, so it cannot come back on reopening; a prepared step that no longer stands is dropped."""
        for item in plan["milestones"]:
            if item["state"] == "set_aside":
                item["evidence"] = [link for link in item["evidence"] if self._current(link)]
        if not self._prepared_valid(plan):
            plan.pop("prepared", None)

    def _due_state(self, item: dict[str, Any]) -> str:
        if item["due"] is None or item["state"] != "open":
            return "none"
        due, today = date.fromisoformat(item["due"]), self._today()
        if due < today:
            return "overdue"
        return "soon" if due <= today + timedelta(days=DUE_SOON_DAYS) else "later"

    def _milestone(self, item: dict[str, Any]) -> dict[str, Any]:
        evidence = [self._evidence(link) for link in item["evidence"]]
        proof = "none"
        if item["state"] == "done":
            proof = "evidence" if any(link["state"] == "current" for link in evidence) else "evidence_lost" if evidence else "owner"
        return {**item, "evidence": evidence, "earlier_hidden": item.get("earlier_hidden", 0), "due_state": self._due_state(item), "proof": proof}

    def _view(self, record: dict[str, Any]) -> dict[str, Any]:
        version, plan = self._memory.goal_plan(record["memory_id"])
        milestones = [self._milestone(item) for item in plan.get("milestones", [])]
        counted = [item for item in milestones if item["state"] != "set_aside"]
        out = {
            "goal_id": record["memory_id"],
            "text": record["text"],
            "text_version": record["version"],
            "plan_version": version,
            "priority": plan.get("priority", "medium"),
            "created_at": record["created_at"],
            "expires_at": record["expires_at"],
            "milestones": milestones,
            "progress": {
                "done": sum(item["state"] == "done" for item in counted),
                "total": len(counted),
                "with_evidence": sum(item["proof"] == "evidence" for item in counted),
            },
        }
        if "prepared" in plan and self._prepared_valid(plan):
            out["prepared"] = plan["prepared"]
        return out

    def goal(self, goal_id: str) -> dict[str, Any]:
        record = self._memory.get(goal_id)
        if record.get("category") != "goal":
            raise CoreError("not_found")
        return self._view(record)

    def listing(self) -> dict[str, Any]:
        """Every current goal, the most important first, and the one place to act next with the rules that chose it."""
        found = self._memory.search("", category="goal", limit=MAX_GOALS)
        goals = [self._view(record) for record in found["items"]]
        goals.sort(key=lambda goal: (PRIORITIES.index(goal["priority"]), goal["created_at"], goal["goal_id"]))
        out: dict[str, Any] = {"as_of": self._today().isoformat(), "goals": goals, "truncated": found["truncated"]}
        focus = self._focus(goals)
        return out if focus is None else {**out, "focus": focus}

    @staticmethod
    def _focus(goals: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The owner's priority decides first, then an overdue or near date, then the plan's own order. Finished goals are never chosen."""
        urgency = {"overdue": 0, "soon": 1}
        choices = []
        for order, goal in enumerate(goals):
            rank = PRIORITIES.index(goal["priority"])
            if goal["progress"]["total"] == 0:
                choices.append(((rank, 2, "9999", order, 0), goal, None))
            for position, item in enumerate(goal["milestones"]):
                if item["state"] == "open":
                    choices.append(((rank, urgency.get(item["due_state"], 2), item["due"] or "9999", order, position), goal, item))
        if not choices:
            return None
        _, goal, item = min(choices, key=lambda choice: choice[0])
        reasons = [f"priority_{goal['priority']}"]
        if item is None:
            return {"goal_id": goal["goal_id"], "reasons": [*reasons, "no_milestones"]}
        reasons.append({"overdue": "overdue", "soon": "due_soon"}.get(item["due_state"], "next_in_plan"))
        return {"goal_id": goal["goal_id"], "milestone_id": item["milestone_id"], "reasons": reasons}

    # -- writing ---------------------------------------------------------------------------------------------------------------------------------
    def create(self, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        milestones = [_new_milestone(item) for item in body.get("milestones", [])]  # refused before anything is saved
        made = self._memory.remember(body["text"], expires_at=body.get("expires_at"), category="goal", owner_active=owner_active)
        plan = {"priority": body.get("priority", "medium"), "milestones": milestones}
        self._memory.save_goal_plan(made["memory_id"], 0, plan, owner_active=owner_active)
        return self.goal(made["memory_id"])

    def change(self, body: dict[str, Any], client: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """One change to one goal's plan, at the version the owner saw. A stale version changes nothing."""
        goal_id, kind = body["goal_id"], body["change"]
        self.goal(goal_id)  # a goal, current and readable now
        version, plan = self._memory.goal_plan(goal_id)
        if version != body["expected_version"]:
            raise CoreError("conflict")
        plan = {"priority": "medium", "milestones": [], **plan}
        self._invalidate(plan)
        if kind == "priority":
            plan["priority"] = _needed(body, "priority")
        elif kind == "prepared":
            self._prepared(plan, body, client)
        elif kind == "add_milestone":
            if len(plan["milestones"]) >= MAX_MILESTONES:
                raise CoreError("invalid_request")
            plan["milestones"].append(_new_milestone({"title": _needed(body, "title"), "due": body.get("due")}))
        else:
            item = self._find(plan, _needed(body, "milestone_id"))
            reworded = kind == "edit_milestone"
            self._change_milestone(item, kind, body)
            if reworded and plan.get("prepared", {}).get("milestone_id") == item["milestone_id"]:
                del plan["prepared"]  # prepared for the old wording or date: not current any more
        self._invalidate(plan)  # after the change too: a milestone set aside no longer carries a prepared step
        self._memory.save_goal_plan(goal_id, version, plan, owner_active=owner_active)
        return self.goal(goal_id)

    @staticmethod
    def _find(plan: dict[str, Any], milestone_id: str) -> dict[str, Any]:
        for item in plan["milestones"]:
            if item["milestone_id"] == milestone_id:
                return item
        raise CoreError("not_found")

    def _prepared(self, plan: dict[str, Any], body: dict[str, Any], client: str) -> None:
        """Remember which ordinary question holds the prepared step. The answer itself stays with that question, under its own rules."""
        task_id = _needed(body, "task_id")
        self._own_task(task_id, client)
        milestone_id = body.get("milestone_id")
        if milestone_id is not None:
            self._find(plan, milestone_id)
        plan["prepared"] = {
            "task_id": task_id,
            "prepared_at": self._clock().isoformat(),
            **({"milestone_id": milestone_id} if milestone_id is not None else {}),
        }

    def _change_milestone(self, item: dict[str, Any], kind: str, body: dict[str, Any]) -> None:
        now = self._clock().isoformat()
        if kind == "edit_milestone":
            title, due = _title(_needed(body, "title")), _due(body.get("due"))
            if (title, due) == (item["title"], item["due"]):
                raise CoreError("conflict")
            # The prior version is kept. Linked evidence no longer proves the new wording: it is dropped, and kept only as a count in the prior version.
            # A completed milestone is open again.
            prior = {"title": item["title"], "due": item["due"], "state": item["state"], "evidence_count": len(item["evidence"]), "replaced_at": now}
            earlier = [*item["earlier"], prior]
            item["earlier_hidden"] = item.get("earlier_hidden", 0) + max(0, len(earlier) - MAX_EARLIER)  # the oldest wording beyond the kept ones is counted
            item["earlier"] = earlier[-MAX_EARLIER:]
            item.update(title=title, due=due, evidence=[])
            if item["state"] == "done":
                item.update(state="open", done_at=None)
        elif kind in ("complete", "link_evidence"):
            if "citation" in body:
                self._link(item, body["citation"], now)
            elif kind == "link_evidence":
                raise CoreError("invalid_request")
            if kind == "complete":
                item.update(state="done", done_at=now)
        elif kind == "unlink_evidence":
            index = _needed(body, "evidence_index")
            if index >= len(item["evidence"]):
                raise CoreError("not_found")
            del item["evidence"][index]
        else:  # reopen, set_aside: the evidence and wording stay
            item.update(state="open" if kind == "reopen" else "set_aside", done_at=None)

    def _link(self, item: dict[str, Any], reference: dict[str, Any], now: str) -> None:
        """Bind the exact passage the owner opened in a finished answer. A temporary chat's answer cannot be used (UC-059): the citation read refuses it."""
        passage, grant = self._citation(reference["task_id"], reference["citation_index"], reference["expected_version"])
        evidence = passage["evidence"]
        if self._binding(evidence["source_id"]) != (grant, evidence["version_sha256"]):
            raise CoreError("source_denied")
        if any(link["evidence"] == evidence for link in item["evidence"]):
            return  # already linked
        if len(item["evidence"]) >= MAX_EVIDENCE:
            raise CoreError("invalid_request")
        item["evidence"].append(
            {"evidence": evidence, "grant": grant, "linked_at": now, "task_id": reference["task_id"], "citation_index": reference["citation_index"]}
        )


def _needed(body: dict[str, Any], name: str) -> Any:
    if name not in body:
        raise CoreError("invalid_request")
    return body[name]


class GoalPort(Protocol):
    """What the API needs for the owner's goals (implemented by `GoalBook`)."""

    def listing(self) -> dict[str, Any]: ...
    def create(self, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]: ...
    def change(self, body: dict[str, Any], client: str, owner_active: Callable[[], bool]) -> dict[str, Any]: ...
