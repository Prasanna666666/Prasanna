"""UC-051: the owner's goals, their milestones and what proves each one.

A goal is a governed memory of category `goal`, so it is corrected, expired and deleted by the same rules as every other saved fact. This module keeps the plan
beside it: a priority the owner can change, milestones with an optional date, and links from a milestone to the exact cited passage that shows progress.

* **Counts and dates are code.** Progress is a count of milestones; overdue and due soon come from the calendar date. No model writes a number here.
* **Evidence stays bound.** A link holds the passage's exact place and source version. When the source changes or its permission ends the link says so and shows no
  text, and the milestone no longer counts as shown by evidence. The owner's own "done" stays.
* **Nothing is erased here except stale proof.** A source whose version changed or stopped being allowed invalidates the proof linked to it, including in set-aside
  history, and any prepared step built from it. A milestone can be set aside and brought back; its earlier wording is kept. Deleting a goal needs the owner's approval, as for any memory.
* **The next step is prepared, not taken.** The local model answers one ordinary question about the milestone it is given. The owner decides what to do with the answer.
* **A prepared step is bound to what it was built from.** It records the goal text version, the plan revision and every linked evidence version of its milestone. Any
  change to one of them makes the step stale, and a stale step is never shown as current.
* **The focus is chosen from the evidence, or the fixed rule says why not.** The local model picks one candidate from a closed set of ids and must quote that id exactly.
  An invalid, unknown or unavailable answer, or too many candidates, falls back to the fixed rule (priority, then date, then the plan's order), labelled as such.
"""

from __future__ import annotations

import hashlib
import json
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
SHOWN_PREPARED = ("task_id", "prepared_at", "milestone_id", "basis")  # what the API 1.1 Goal contract allows of a prepared step
MAX_PREPARED = 200  # prepared steps one goal may ever have: each task id is kept, so a result never loses its basis without being refused
MAX_TITLE = 200
DUE_SOON_DAYS = 7
QUESTION_GOAL, QUESTION_MILESTONE, QUESTION_DONE = 100, 120, 40  # characters of each part of the prepared question
QUESTION_LIMIT = 500  # the chat's limit for one question: a longer question is refused, never cut
QUESTION_EVIDENCE = 160  # characters of the owner's linked source words that may be put in the question
MAX_FOCUS = 8  # the most candidates the local model is asked to choose from; more falls back to the fixed rule
FOCUS_TEXT_LIMIT = 1400  # the candidate list is one passage, so it must fit in one source block (1,500 characters)
FOCUS_QUESTION = (
    "Which one candidate id below is the most material next step for the owner's goals, judged from the evidence listed with it? "
    "Quote only that candidate id, exactly as written."
)


class GoalMemory(Protocol):
    """Store of goal memory entries, supporting search, lookup, plan storage and remembering."""

    def search(self, query: str = "", source_id: str | None = None, *, category: str | None = None, limit: int | None = 200) -> dict[str, Any]:
        """Search goal memory entries by query, source and category, up to a limit."""
        ...

    def get(self, memory_id: str) -> dict[str, Any]:
        """Return the memory entry with the given ID."""
        ...

    def goal_plan(self, memory_id: str) -> tuple[int, dict[str, Any]]:
        """Return the plan of a goal with its version."""
        ...

    def save_goal_plan(self, memory_id: str, expected_version: int, plan: dict[str, Any], *, owner_active: Callable[[], bool]) -> int:
        """Save the plan of a goal if the expected version still matches and the owner is active."""
        ...

    def remember(self, text: str, *, expires_at: str | None = None, category: str | None = None, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Store a new memory entry with its text, expiry and category when the owner is active."""
        ...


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


def _moment(text: str) -> datetime:
    """A stored time as an aware moment. The ask time of a task is kept in whole seconds, so a question's time is never later than its true time."""
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.astimezone()


def plan_revision(plan: dict[str, Any]) -> str:
    """The meaningful plan at one moment: its priority, and each milestone's wording, date, state and exact linked proof (the grant and the passage's source version).
    A prepared step is built from one revision. The prepared step itself and the earlier wording are not part of it."""
    shape = {
        "priority": plan.get("priority", "medium"),
        "milestones": [
            {
                "milestone_id": item["milestone_id"],
                "title": item["title"],
                "due": item["due"],
                "state": item["state"],
                "evidence": [[link["grant"], link["evidence"]] for link in item["evidence"]],
            }
            for item in plan.get("milestones", [])
        ],
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()[:32]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def next_step_question(goal: dict[str, Any], milestone_id: str | None) -> str:
    """The ordinary question Atlas asks the local model to prepare a next step. It uses the owner's own words from this goal and the passages the owner has
    linked to the milestone while their source is still allowed and unchanged. A link whose source is no longer allowed is never used."""
    chosen = next((item for item in goal["milestones"] if item["milestone_id"] == milestone_id), None)
    done = [_short(item["title"], QUESTION_DONE) for item in goal["milestones"] if item["state"] == "done"][-2:]
    # The priority is part of the question, so a question asked before a priority change no longer matches the goal and is refused as stale.
    about = f"my {goal.get('priority', 'medium')} priority goal: {_short(goal['text'], QUESTION_GOAL)}."
    if chosen is None:
        return f"Using my records, what should the first milestone be for {about}"
    due = f" It is due {chosen['due']}." if chosen["due"] else ""
    finished = f" Already done: {'; '.join(done)}." if done else ""
    text = f"Using my records, what is the next step to finish “{_short(chosen['title'], QUESTION_MILESTONE)}”? It is a milestone of {about}{due}{finished}"
    lead, tail = " The sources I linked to it say: “", "”."
    words = " ".join(link["preview"]["text"] for link in chosen["evidence"] if link["state"] == "current")
    room = min(QUESTION_EVIDENCE, QUESTION_LIMIT - len(text) - len(lead) - len(tail))
    return f"{text}{lead}{_short(words, room)}{tail}" if words and room > 1 else text


def _candidates(goals: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """What the focus may be: every open milestone, and every goal that has no counted milestone yet. Finished goals are never candidates."""
    out: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for goal in goals:
        if goal["progress"]["total"] == 0:
            out.append((goal, None))
        out.extend((goal, item) for item in goal["milestones"] if item["state"] == "open")
    return out


def _candidate_id(goal: dict[str, Any], item: dict[str, Any] | None) -> str:
    return goal["goal_id"] if item is None else item["milestone_id"]


def _candidate_line(goal: dict[str, Any], item: dict[str, Any] | None) -> str:
    """One candidate as the local model reads it: its id, the step, the goal, the priority, the date and the words of its current linked evidence."""
    if item is None:
        return f"{goal['goal_id']} | no step yet | {_short(goal['text'], 25)} | {goal['priority']}"
    words = " ".join(" ".join(link["preview"]["text"].split()) for link in item["evidence"] if link["state"] == "current")
    evidence = _short(words, 40) if words else "none"
    return f"{item['milestone_id']} | {_short(item['title'], 40)} | {_short(goal['text'], 25)} | {goal['priority']} | due {item['due'] or 'none'} | evidence: {evidence}"


class GoalBook:
    """Book of goals with their milestones, plans and links to work."""

    def __init__(  # noqa: PLR0913 - explicit ports: memory, source citation and binding, preview, task ownership, clock, and the local model
        self,
        memory: GoalMemory,
        *,
        citation: Callable[[str, int, str], tuple[dict[str, Any], str]],
        binding: Callable[[str], SourceBinding | None],
        preview: Callable[[dict[str, Any]], dict[str, Any]],
        own_task: Callable[[str, str], tuple[str, str]],  # the owner's own ordinary question: its exact text and when it was asked, or refused
        clock: Callable[[], datetime],
        today: Callable[[], date],
        focus_quotes: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]] | None = None,
    ) -> None:
        self._memory, self._citation, self._binding, self._preview = memory, citation, binding, preview
        self._own_task, self._clock, self._today = own_task, clock, today
        self._focus_quotes = focus_quotes  # the local model, asked a question about one text and answering with exact quotes
        self._focus_memo: dict[str, str] = {}  # the last model choice, by the complete revision it was made from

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

    @staticmethod
    def _basis(plan: dict[str, Any], item: dict[str, Any] | None, view: dict[str, Any]) -> dict[str, Any]:
        """What a prepared step is built from: the goal text version (each correction makes a new one), the plan revision, and the exact version of every linked
        source of its milestone. The digest of the exact question is kept beside it, not in it (see `_prepared`)."""
        evidence = (
            []
            if item is None
            else [{"source_id": link["evidence"]["source_id"], "version_sha256": link["evidence"]["version_sha256"]} for link in item["evidence"]]
        )
        return {"text_version": view["text_version"], "plan_revision": plan_revision(plan), "evidence": evidence}

    def _prepared_current(self, plan: dict[str, Any], view: dict[str, Any]) -> bool:
        """A prepared step stands only while its basis is the goal as it is now, its milestone is open or done, and its linked sources still stand."""
        prepared = plan["prepared"]
        milestone_id = prepared.get("milestone_id")
        item = None
        if milestone_id is not None:
            item = next((found for found in plan.get("milestones", []) if found["milestone_id"] == milestone_id), None)
            if item is None or item["state"] == "set_aside":
                return False
        if prepared.get("question_sha256") is None or prepared.get("basis") != self._basis(plan, item, view):
            return False
        return item is None or all(self._current(link) for link in item["evidence"])

    @staticmethod
    def _retire(plan: dict[str, Any]) -> None:
        """A prepared step that stops standing is kept, with its basis, among the last few: a result linked later must still match its own basis."""
        if "prepared" in plan:
            retired = plan.pop("prepared")
            plan["prepared_history"] = [*plan.get("prepared_history", []), retired][-MAX_EARLIER:]

    def _invalidate(self, plan: dict[str, Any], view: dict[str, Any]) -> None:
        """Run before and after every change: stale proof of a set-aside milestone is dropped, so it cannot come back on reopening; a prepared step that no longer
        stands on the goal as it now is, is dropped."""
        for item in plan["milestones"]:
            if item["state"] == "set_aside":
                item["evidence"] = [link for link in item["evidence"] if self._current(link)]
        if "prepared" in plan and not self._prepared_current(plan, view):
            self._retire(plan)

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

    def _view(self, record: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """One goal as the owner sees it, and the complete revision of its plan (not a preview) that the focus choice is keyed by."""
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
        if "prepared" in plan and self._prepared_current(plan, out):
            out["prepared"] = {key: value for key, value in plan["prepared"].items() if key in SHOWN_PREPARED}  # the question's digest is kept, not shown
        return out, plan_revision(plan)

    def goal(self, goal_id: str) -> dict[str, Any]:
        """Return the goal with the given ID, raising an error when the record is not a goal."""
        record = self._memory.get(goal_id)
        if record.get("category") != "goal":
            raise CoreError("not_found")
        return self._view(record)[0]

    def listing(self, cursor: str | None = None, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """The owner's goals, the most important first, one page of MAX_GOALS at a time. The first page also names the one place to act next, chosen from
        the evidence or by the fixed rule, and labelled. `cursor` is the goal id the previous page ended with; a goal no longer listed is a conflict."""
        found = self._memory.search("", category="goal", limit=None)
        viewed = [self._view(record) for record in found["items"]]
        goals = [view for view, _ in viewed]
        revisions = {view["goal_id"]: revision for view, revision in viewed}
        goals.sort(key=lambda goal: (PRIORITIES.index(goal["priority"]), goal["created_at"], goal["goal_id"]))
        start = 0
        if cursor is not None:
            at = next((i for i, goal in enumerate(goals) if goal["goal_id"] == cursor), None)
            if at is None:
                raise CoreError("conflict")
            start = at + 1
        page = goals[start : start + MAX_GOALS]
        truncated = len(goals) > start + MAX_GOALS
        out: dict[str, Any] = {"as_of": self._today().isoformat(), "goals": page, "truncated": truncated}
        if truncated:
            out["next_cursor"] = page[-1]["goal_id"]
        if cursor is not None:
            return out
        focus = self._focus(goals[:MAX_GOALS], owner_active, revisions)
        return out if focus is None else {**out, "focus": focus}

    def _focus(self, goals: list[dict[str, Any]], owner_active: Callable[[], bool], revisions: dict[str, str]) -> dict[str, Any] | None:
        """The local model chooses one candidate by quoting its id exactly. Otherwise the fixed rule chooses, and the reply names the reason the model did not."""
        candidates = _candidates(goals)
        if not candidates:
            return None
        chosen, reason = self._model_choice(candidates, owner_active, revisions)
        if chosen is not None:
            goal, item = chosen
            return {
                "goal_id": goal["goal_id"],
                **({"milestone_id": item["milestone_id"]} if item is not None else {}),
                "reasons": ["model_chosen"],
                "selected_by": "local_model",
            }
        goal, item = self._fixed_choice(goals)
        reasons = [f"priority_{goal['priority']}"]
        if item is None:
            fixed: dict[str, Any] = {"goal_id": goal["goal_id"], "reasons": [*reasons, "no_milestones"]}
        else:
            reasons.append({"overdue": "overdue", "soon": "due_soon"}.get(item["due_state"], "next_in_plan"))
            fixed = {"goal_id": goal["goal_id"], "milestone_id": item["milestone_id"], "reasons": reasons}
        return {**fixed, "selected_by": "fixed_rule", "fallback": reason}

    @staticmethod
    def _fixed_choice(goals: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """The fixed rule: the owner's priority decides first, then an overdue or near date, then the plan's own order. Finished goals are never chosen."""
        urgency = {"overdue": 0, "soon": 1}
        choices = []
        for order, goal in enumerate(goals):
            rank = PRIORITIES.index(goal["priority"])
            if goal["progress"]["total"] == 0:
                choices.append(((rank, 2, "9999", order, 0), goal, None))
            for position, item in enumerate(goal["milestones"]):
                if item["state"] == "open":
                    choices.append(((rank, urgency.get(item["due_state"], 2), item["due"] or "9999", order, position), goal, item))
        _, goal, item = min(choices, key=lambda choice: choice[0])
        return goal, item

    def _model_choice(
        self,
        candidates: list[tuple[dict[str, Any], dict[str, Any] | None]],
        owner_active: Callable[[], bool],
        revisions: dict[str, str],
    ) -> tuple[tuple[dict[str, Any], dict[str, Any] | None] | None, str]:
        """The local model's choice from the closed set of candidate ids. Returns the choice, or no choice and the fallback reason.
        The answer is kept under the complete revision of every candidate's goal (text, version, whole plan with its exact evidence), not under the
        shortened lines the model reads: a change beyond a preview's length must ask again."""
        if len(candidates) > MAX_FOCUS:
            return None, "too_many_candidates"
        lines = [_candidate_line(goal, item) for goal, item in candidates]
        text = "\n".join(lines)
        if len(text) > FOCUS_TEXT_LIMIT:
            return None, "too_long"
        by_id = {_candidate_id(goal, item): (goal, item) for goal, item in candidates}
        revision = [
            [
                goal["goal_id"],
                goal["text_version"],
                goal["text"],
                revisions[goal["goal_id"]],
                _candidate_id(goal, item),
                line,
                # whether each linked source still stands: a change past the shortened line must ask again
                [link["state"] for milestone in goal["milestones"] for link in milestone["evidence"]],
            ]
            for (goal, item), line in zip(candidates, lines, strict=True)
        ]
        key = hashlib.sha256(json.dumps(revision, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if key not in self._focus_memo:
            # The digest the local model's reading is checked against is the digest of the text it is shown, as the reviewed-text check requires.
            pick, reason = self._ask_model(text, hashlib.sha256(text.encode()).hexdigest(), by_id, owner_active)
            if pick is None:
                return None, reason
            self._focus_memo = {key: pick}  # the last answer only: the same revision is not asked again
        return by_id[self._focus_memo[key]], ""

    def _ask_model(
        self, text: str, digest: str, by_id: dict[str, tuple[dict[str, Any], dict[str, Any] | None]], owner_active: Callable[[], bool]
    ) -> tuple[str | None, str]:
        """Ask the local model which candidate id is the most material. Its answer counts only if it quotes exactly one candidate id, nothing else."""
        if self._focus_quotes is None:
            return None, "model_unavailable"
        try:
            reply = self._focus_quotes(text, digest, FOCUS_QUESTION, owner_active)
        except CoreError:
            return None, "model_unavailable"
        quoted = {quote.strip() for quote in reply.get("quotes", [])}
        if len(quoted) != 1 or next(iter(quoted)) not in by_id:
            return None, "invalid_choice"
        return next(iter(quoted)), ""

    # -- writing ---------------------------------------------------------------------------------------------------------------------------------
    def create(self, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Create a goal with its milestones and text when the owner is active."""
        milestones = [_new_milestone(item) for item in body.get("milestones", [])]  # refused before anything is saved
        made = self._memory.remember(body["text"], expires_at=body.get("expires_at"), category="goal", owner_active=owner_active)
        plan = {"priority": body.get("priority", "medium"), "milestones": milestones}
        self._memory.save_goal_plan(made["memory_id"], 0, plan, owner_active=owner_active)
        return self.goal(made["memory_id"])

    def change(self, body: dict[str, Any], client: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """One change to one goal's plan, at the version the owner saw. A stale version changes nothing."""
        goal_id, kind = body["goal_id"], body["change"]
        view = self.goal(goal_id)  # a goal, current and readable now
        version, plan = self._memory.goal_plan(goal_id)
        if version != body["expected_version"]:
            raise CoreError("conflict")
        plan = {"priority": "medium", "milestones": [], **plan}
        self._invalidate(plan, view)
        if kind == "priority":
            plan["priority"] = _needed(body, "priority")
            plan["priority_at"] = self._clock().isoformat()  # a question asked before this moment is stale, even if it names the same priority again
        elif kind == "prepared":
            self._prepared(plan, body, client, view)
        elif kind == "add_milestone":
            if len(plan["milestones"]) >= MAX_MILESTONES:
                raise CoreError("invalid_request")
            plan["milestones"].append(_new_milestone({"title": _needed(body, "title"), "due": body.get("due")}))
        else:
            item = self._find(plan, _needed(body, "milestone_id"))
            if "citation" in body:
                self._check_result(plan, item["milestone_id"], view, body["citation"])
            reworded = kind == "edit_milestone"
            self._change_milestone(item, kind, body)
            if reworded and plan.get("prepared", {}).get("milestone_id") == item["milestone_id"]:
                self._retire(plan)  # prepared for the old wording or date: not current any more
        self._invalidate(plan, view)  # after the change too: any change to what the step was built from makes it stale
        self._memory.save_goal_plan(goal_id, version, plan, owner_active=owner_active)
        if kind == "prepared" and "prepared" not in plan:
            raise CoreError("conflict", body["task_id"])  # a linked source moved on: the question is kept as a retired step, and the owner is told
        return self.goal(goal_id)

    @staticmethod
    def _find(plan: dict[str, Any], milestone_id: str) -> dict[str, Any]:
        for item in plan["milestones"]:
            if item["milestone_id"] == milestone_id:
                return item
        raise CoreError("not_found")

    def _prepared(self, plan: dict[str, Any], body: dict[str, Any], client: str, view: dict[str, Any]) -> None:
        """Remember which ordinary question holds the prepared step, and the exact revision it is built from. The owner's form names the goal text version the
        question was built from (`text_version`), and that version must still be the current one: a shortened question can match a different wording, so the
        exact question and the exact text version must both match. A question about something else is refused. The answer stays with that question."""
        task_id = _needed(body, "task_id")
        question, asked_at = self._own_task(task_id, client)
        milestone_id = body.get("milestone_id")
        item = None if milestone_id is None else self._find(plan, milestone_id)
        if body.get("text_version") != view["text_version"] or question != next_step_question(view, milestone_id).strip():
            raise CoreError("conflict", task_id)
        if plan.get("priority_at") is not None and _moment(asked_at) < _moment(plan["priority_at"]):
            raise CoreError("conflict", task_id)  # asked before the current priority was set (even if it was the same priority then): stale
        if len(plan.get("prepared_tasks", [])) >= MAX_PREPARED:
            raise CoreError("invalid_request", task_id)  # every prepared task is kept, so the record of this goal is full
        self._retire(plan)  # a step prepared before is replaced: it is kept with its own basis
        plan["prepared"] = {
            "task_id": task_id,
            "prepared_at": self._clock().isoformat(),
            "basis": self._basis(plan, item, view),
            "question_sha256": _digest(question),
            **({"milestone_id": milestone_id} if milestone_id is not None else {}),
        }
        plan["prepared_tasks"] = [*plan.get("prepared_tasks", []), task_id]

    def _check_result(self, plan: dict[str, Any], milestone_id: str, view: dict[str, Any], reference: Any) -> None:
        """A result linked as evidence must be the step prepared for this same milestone, and its basis must still be the goal as it is now (the same goal
        text, plan revision, and evidence source ids and version hashes). Otherwise the link is refused. A prepared result whose basis is no longer kept (only
        the last few are) is refused too, and never treated as an ordinary answer. A result that was never prepared is an ordinary answer."""
        task_id = reference.get("task_id") if isinstance(reference, dict) else None
        item = self._find(plan, milestone_id)
        for entry in [plan.get("prepared"), *plan.get("prepared_history", [])]:
            if entry is not None and entry["task_id"] == task_id:
                stale = not all(self._current(link) for link in item["evidence"])  # the evidence revision now, not only the one stored
                if entry.get("milestone_id") != milestone_id or entry["basis"] != self._basis(plan, item, view) or stale:
                    raise CoreError("conflict", task_id)
                return
        if task_id in plan.get("prepared_tasks", []):
            raise CoreError("conflict", task_id)  # prepared, but its basis is no longer kept: refused, not relabelled as matching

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

    def listing(self, cursor: str | None = None) -> dict[str, Any]:
        """Return a page of goals listed from a cursor."""
        ...

    def create(self, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Create a goal from the request body when the owner is active."""
        ...

    def change(self, body: dict[str, Any], client: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Change a goal for a client from the request body when the owner is active."""
        ...
