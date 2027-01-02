"""UC-065 and UC-066: the owner's weekly plan and household projects, kept in the encrypted owner-records store.

`meal_week.py` holds the rules of the week; this module holds the rules of a project's quotes and the one place both are stored. Each
workspace is one document with a revision: a change names the revision it was made from and is refused as a conflict when that is not
the current one, so two open pages cannot overwrite each other. Rooms, items, warranties and the owner's own grocery items are ordinary
records (`inventory`, `groceries`) changed through the Action Gateway, with its receipts and undo.

Quotes are compared from the figures the owner copied from a named source. A figure that was not given stays unknown: it is never
guessed, a quote whose total cannot be established is not ranked, and two currencies are not converted. Nothing is ordered, booked, paid
or sent from here.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

from . import meal_week
from .energy_rooms import EnergyRooms
from .errors import CoreError
from .household_quote import validate_reviewed_quote
from .memory import OWNER_KINDS, PERSON_TOPIC, MemoryPort

WEEK, PROJECTS = "week", "projects"
STAGES = ("idea", "collecting_quotes", "chosen", "under_way", "done")
PARTS = ("labour_minor", "materials_minor", "other_minor")
FIGURES = ("total_minor", *PARTS, "tax_minor")
OPTIONAL = ("tax_included", "start_on", "duration_days", "warranty_months", "valid_until")
MAX_PROJECTS, MAX_QUOTES, MAX_SCOPE = 40, 8, 30
TWO = 2


class WorkspaceStore(Protocol):
    """Store that holds the household workspace state with a revision for safe writes."""

    def household(self, name: str) -> tuple[int, dict[str, Any] | None]:
        """Return the revision and state of the household workspace."""
        ...

    def save_household(self, name: str, expected: int, state: dict[str, Any], owner_active: Callable[[], bool]) -> int | None:
        """Save the household state if the expected revision still matches and the owner is active."""
        ...


def _line(text: str) -> str:
    joined = " ".join(text.split())
    if not joined:
        raise CoreError("invalid_request")
    return joined


def _real_day(text: str | None) -> str | None:
    if text is not None and (not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) or not _is_day(text)):
        raise CoreError("invalid_request")
    return text


def _is_day(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def comparable_total(quote: dict[str, Any]) -> int | None:
    """What the quote costs with tax, or None when its own figures do not establish that. A stated total that disagrees with its own parts and
    tax is unresolved: it is not used, so the quote is not ranked as cheaper or dearer until the figures agree."""
    if _adds_up(quote) is False:
        return None
    total, tax, parts = quote["total_minor"], quote["tax_minor"], [quote[p] for p in PARTS]
    if total is not None and quote["tax_included"] is True:
        return int(total)
    if total is not None:
        return int(total) + int(tax) if quote["tax_included"] is False and tax is not None else None
    return None if tax is None or None in parts else sum(parts) + int(tax)


def _adds_up(quote: dict[str, Any]) -> bool | None:
    """Whether the stated total agrees with the stated parts; None when there is not enough to check."""
    parts = [quote[p] for p in PARTS]
    if quote["total_minor"] is None or None in parts:
        return None
    base, tax = sum(parts), quote["tax_minor"]
    if quote["tax_included"] is False:
        return bool(quote["total_minor"] == base)
    if quote["tax_included"] is True and tax is not None:
        return bool(quote["total_minor"] == base + tax)
    allowed = {base} if tax is None else {base, base + tax}
    return True if quote["total_minor"] in allowed else None if tax is None else False


def _quote_view(quote: dict[str, Any]) -> dict[str, Any]:
    return {
        **quote,
        "comparable_total_minor": comparable_total(quote),
        "adds_up": _adds_up(quote),
        "unknown": [name for name in (*FIGURES, *OPTIONAL) if quote[name] is None],
    }


def _stance(quote: dict[str, Any], key: str) -> str:
    """Whether one quote includes, excludes or does not state one part of the work (`key` is its casefolded name)."""
    if key in {i.casefold() for i in quote["includes"]}:
        return "included"
    return "excluded" if key in {i.casefold() for i in quote["excludes"]} else "not_stated"


def _scope_rows(quotes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each part of the work named by any quote, with every quote's stance on it, in casefolded order."""
    scope: dict[str, str] = {}
    for quote in quotes:
        for item in (*quote["includes"], *quote["excludes"]):
            scope.setdefault(item.casefold(), item)
    return [{"item": scope[key], "quotes": [{"quote_id": q["id"], "stance": _stance(q, key)} for q in quotes]} for key in sorted(scope)]


def _same_scope(rows: list[dict[str, Any]]) -> bool:
    """True when every quote takes the same stated stance on every part, and there is at least one part."""
    return all(len({cell["stance"] for cell in row["quotes"]}) == 1 and row["quotes"][0]["stance"] != "not_stated" for row in rows) and bool(rows)


def compare_quotes(quotes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The quotes side by side: the lowest established total, and each part of the work as included, excluded or not stated."""
    if len(quotes) < TWO:
        return None
    one_currency = len({q["currency"] for q in quotes}) == 1
    totals = {q["id"]: comparable_total(q) for q in quotes}
    known = sorted((total, identity) for identity, total in totals.items() if total is not None)
    ranked = one_currency and len(known) == len(quotes)
    rows = _scope_rows(quotes)
    reason = None if ranked else "different_currencies" if not one_currency else "total_not_established"
    tie = ranked and known[0][0] == known[1][0]
    return {
        "lowest": known[0][1] if ranked and not tie else None,
        "difference_minor": known[1][0] - known[0][0] if ranked else None,
        "not_ranked": reason,
        "not_established": [q["id"] for q in quotes if totals[q["id"]] is None],
        "scope": rows,
        "same_scope": _same_scope(rows),
    }


def _scope(items: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for item in items:
        seen.setdefault(_line(item).casefold(), _line(item))
    return list(seen.values())[:MAX_SCOPE]


def _new_quote(state: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    validate_reviewed_quote(body)
    includes, excludes = _scope(body["includes"]), _scope(body["excludes"])
    if {i.casefold() for i in includes} & {e.casefold() for e in excludes}:
        raise CoreError("invalid_request")
    identity = f"quote-{state['next']}"
    state["next"] += 1
    return {
        "id": identity,
        "supplier": _line(body["supplier"]),
        "source": body["source"] if body.get("evidence") else _line(body["source"]),
        "source_date": _real_day(body["source_date"]),
        "currency": body["currency"],
        **{name: body[name] for name in FIGURES},
        **{name: body[name] for name in OPTIONAL},
        "start_on": _real_day(body["start_on"]),
        "valid_until": _real_day(body["valid_until"]),
        "includes": includes,
        "excludes": excludes,
        **({"evidence": body["evidence"]} if body.get("evidence") else {}),
    }


def change_projects(state: dict[str, Any], body: dict[str, Any]) -> None:
    """Apply a project change from the request body to the household state."""
    op = body["op"]
    if op == "project":
        if len(state["projects"]) >= MAX_PROJECTS:
            raise CoreError("invalid_request")
        state["projects"].append({"id": f"project-{state['next']}", "title": _line(body["title"]), "stage": "idea", "chosen": None, "quotes": []})
        state["next"] += 1
        return
    project = next((p for p in state["projects"] if p["id"] == body["project_id"]), None)
    if project is None:
        raise CoreError("not_found")
    if op == "stage":
        if body["stage"] not in STAGES:
            raise CoreError("invalid_request")
        project["stage"] = body["stage"]
    elif op == "quote":
        if len(project["quotes"]) >= MAX_QUOTES:
            raise CoreError("invalid_request")
        project["quotes"].append(_new_quote(state, body))
    elif op in ("choose", "remove_quote"):
        _choose_or_remove_quote(project, op, body["quote_id"])
    else:
        raise CoreError("invalid_request")


def _choose_or_remove_quote(project: dict[str, Any], op: str, quote_id: Any) -> None:
    """Choose a quote (or clear the choice with None), or remove a quote and any choice of it."""
    if quote_id not in {q["id"] for q in project["quotes"]} and not (op == "choose" and quote_id is None):
        raise CoreError("not_found")
    if op == "choose":
        project["chosen"] = quote_id
    else:
        project["quotes"] = [q for q in project["quotes"] if q["id"] != quote_id]
        project["chosen"] = None if project["chosen"] == quote_id else project["chosen"]


class Household:
    """The owner's two workspaces. `preferences` reads the owner's own saved preference statements each time, so a corrected or deleted
    preference changes the constraints at once."""

    def __init__(
        self,
        store: WorkspaceStore,
        today: Callable[[], date],
        preferences: Callable[[], list[str]],
        energy_rooms: EnergyRooms | None = None,
        *,
        meal_prepare: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]] | None = None,
        meal_goals: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> None:
        self._store, self._today, self._preferences = store, today, preferences
        self._energy_rooms = energy_rooms
        self._meal_prepare, self._meal_goals = meal_prepare, meal_goals or (list)

    def _load(self, name: str) -> tuple[int, dict[str, Any]]:
        revision, state = self._store.household(name)
        return revision, state if state is not None else meal_week.empty() if name == WEEK else {"projects": [], "next": 1}

    def read(self, name: str) -> dict[str, Any]:
        """Read the named household view, such as the energy rooms view."""
        if name == "energy_rooms":
            if self._energy_rooms is None:
                raise CoreError("not_found")
            return self._energy_rooms.read()
        return self._view(name, *self._load(name))

    def _view(self, name: str, revision: int, state: dict[str, Any]) -> dict[str, Any]:
        if name == WEEK:
            return meal_week.view(state, revision, self._preferences(), goals=self._meal_goals())
        return {
            "revision": revision,
            "projects": [{**p, "quotes": [_quote_view(q) for q in p["quotes"]], "comparison": compare_quotes(p["quotes"])} for p in state["projects"]],
        }

    def change(self, name: str, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Change the named household view from the request body when the owner is active."""
        if name == "energy_rooms":
            if self._energy_rooms is None:
                raise CoreError("not_found")
            return self._energy_rooms.change(body, owner_active)
        if any(isinstance(value, float) for value in body.values()):  # JSON 2.0 passes as an integer; every number kept here is a whole one
            raise CoreError("invalid_request")
        revision, stored = self._load(name)
        if body["revision"] != revision:
            raise CoreError("conflict")
        state = copy.deepcopy(stored)
        if name == WEEK:
            preferences, goals = self._preferences(), self._meal_goals()
            meal_week.change(state, body, self._today(), preferences, goals=goals, prepare=self._meal_prepare, owner_active=owner_active)
            if not owner_active() or (body["op"] == "propose" and (preferences != self._preferences() or goals != self._meal_goals())):
                raise CoreError("conflict")
        else:
            change_projects(state, body)
        saved = self._store.save_household(name, revision, state, owner_active)
        if saved is None:
            raise CoreError("conflict")
        return self._view(name, saved, state)


def owner_preferences(memory: MemoryPort | None) -> list[str]:
    """The owner's own preference statements from the governed memory. A fact learned from a document, and a preference about a named person,
    are not the owner's diet."""
    if memory is None:
        return []
    rows = memory.search("", category="preference", limit=None)["items"]
    return [r["text"] for r in rows if r.get("provenance", {}).get("kind") in OWNER_KINDS and not (r.get("topic") or "").startswith(PERSON_TOPIC)]


def owner_goals(memory: MemoryPort | None) -> list[dict[str, Any]]:
    """Only current owner-authored goal identities/versions are selectable by the meal planner; none is selected by default."""
    if memory is None:
        return []
    rows = memory.search("", category="goal", limit=meal_week.MAX_GOALS)["items"]
    return [
        {"goal_id": r["memory_id"], "version": r["version"], "text": r["text"]}
        for r in rows
        if r.get("provenance", {}).get("kind") in OWNER_KINDS and not (r.get("topic") or "").startswith(PERSON_TOPIC)
    ]
