"""UC-065: one week of meals and owner-approved activity, prepared from the owner's stated preferences, food labels and recipes.

Everything here is a pure function over one small state document; `household.py` stores it. The rules:

* **Exact amounts.** Every ingredient is held per serving in thousandths of its unit (g, ml or piece), so a serving change or a swap
  multiplies whole numbers and nothing is rounded. The shopping amounts are the sum of the week's meals, less what the owner counted
  at home, less what was checked off.
* **Constraints from the owner only.** They come from the owner's own saved preferences and the groups the owner ticked. A food that
  conflicts is never proposed. A packaged or unknown food without a label is shown as unknown, never as suitable: `suitability` is not a
  claim this module makes.
* **Activity is never prescribed.** Only activities the owner entered and approved appear. Atlas invents none, changes no duration and
  gives no clinical advice. What was done is recorded by the owner.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import CoreError
from .ingredient_check import TERMS, check_label
from .vocabulary import load as vocabulary_load

FOODS: dict[str, dict[str, Any]] = vocabulary_load("starter_foods", "dict")
RECIPES: tuple[dict[str, Any], ...] = vocabulary_load("starter_recipes", "tuple")
DIETS: dict[str, tuple[str, ...]] = vocabulary_load("diet_words", "dict_tuples")
GROUPS = tuple(sorted(TERMS))
SLOTS = ("breakfast", "lunch", "dinner")
UNITS = ("g", "ml", "piece")
WEEK = 7
MILLI = 1000
MAX_MILLI = 1_000_000 * MILLI
MAX_SERVINGS = 20
MAX_NAME = 60
MAX_LABELS, MAX_RECIPES, MAX_PANTRY, MAX_ROUTINE, MAX_LOG = 100, 60, 200, 21, 1000
MAX_ALTERNATIVES = 12
MAX_QUOTED = 200
HISTORY_WEEKS = 8
LOG_BACK_DAYS = 31
PLAN_REACH_DAYS = 366
_NOT = r"(?:non-?|(?:not|no longer|never|isn'?t|niet|geen)\s+(?:a\s+|an\s+|strictly\s+|een\s+)?)"
_DIET = {word: (re.compile(rf"\b{word}s?\b", re.IGNORECASE), re.compile(_NOT + rf"{word}\b", re.IGNORECASE)) for word in DIETS}
_GROUP = rf"(?:{'|'.join(GROUPS)}|egg|mushroom)"
_AVOID = re.compile(
    rf"\b(?:no|avoid|avoids|without|don'?t eat|do not eat|never eat|allergic to|geen)\s+(?:any\s+)?({_GROUP}(?:(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or|en|of)\s+){_GROUP})*)\b",
    re.IGNORECASE,
)
_ONE_GROUP = re.compile(_GROUP, re.IGNORECASE)


def empty() -> dict[str, Any]:
    return {
        "week_start": None,
        "avoid": [],
        "meals": {},
        "labels": {},
        "recipes": [],
        "pantry": {},
        "bought": {},
        "routine": [],
        "log": {},
        "archive": [],
        "next": 1,
    }


def _bad() -> CoreError:
    return CoreError("invalid_request")


def food_name(raw: str) -> str:
    name = " ".join(unicodedata.normalize("NFC", raw).lower().split())
    if not 1 <= len(name) <= MAX_NAME or "|" in name or not name.isprintable():
        raise _bad()
    return name


def to_milli(text: str) -> int:
    try:
        value = Decimal(text) * MILLI
    except InvalidOperation:
        raise _bad() from None
    if value != value.to_integral_value() or not 0 <= value <= MAX_MILLI:
        raise _bad()
    return int(value)


def from_milli(value: int) -> str:
    whole, part = divmod(value, MILLI)
    return str(whole) if part == 0 else f"{whole}.{part:03d}".rstrip("0")


def saved_constraints(preferences: Iterable[str]) -> list[dict[str, str]]:
    """The food groups the owner's own saved preferences rule out, each with the words it was read from. A negated diet is not a diet."""
    found: dict[str, str] = {}
    for text in preferences:
        groups = {group for word, (said, denied) in _DIET.items() if said.search(text) and not denied.search(text) for group in DIETS[word]}
        groups |= {
            {"egg": "eggs", "mushroom": "mushrooms"}.get(name.lower(), name.lower()) for said in _AVOID.findall(text) for name in _ONE_GROUP.findall(said)
        }
        for group in groups:
            found.setdefault(group, " ".join(text.split())[:MAX_QUOTED])
    return [{"group": group, "from": "saved_preference", "words": found[group]} for group in sorted(found)]


def constraints(state: dict[str, Any], preferences: Iterable[str]) -> list[dict[str, str]]:
    saved = saved_constraints(preferences)
    known = {row["group"] for row in saved}
    return saved + [{"group": group, "from": "chosen", "words": ""} for group in state["avoid"] if group not in known]


def check_food(food: str, exclusions: list[str], labels: dict[str, Any]) -> dict[str, Any]:
    """What is known about one food against the exclusions, and from what. It never says that a food is suitable."""

    def result(state: str, basis: str, terms: Iterable[str] = ()) -> dict[str, Any]:
        return {"state": state, "basis": basis, "terms": sorted(set(terms))}

    if not exclusions:
        return result("not_checked", "none")
    known, label = FOODS.get(food), labels.get(food)
    if label is not None and (matched := check_label(label["text"], exclusions)["matches"]):
        return result("conflict", "label", (term for match in matched for term in match["terms"]))
    if known is not None and (hits := set(known["groups"]) & set(exclusions)):
        return result("conflict", "food_type", hits)
    if known is None and (named := check_label(food, exclusions)["matches"]):
        return result("conflict", "food_name", (term for match in named for term in match["terms"]))
    fresh = known is not None and not known["packaged"]
    return result("no_match", "label" if label is not None else "food_type") if label is not None or fresh else result("unknown", "no_label")


def _recipes(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every recipe by name; the owner's own recipe replaces a starter one of the same name."""
    book = {
        recipe["name"]: {
            "slot": recipe["slot"],
            "origin": "starter",
            "ingredients": [{"food": i["food"], "unit": FOODS[i["food"]]["unit"], "milli": to_milli(i["amount"])} for i in recipe["ingredients"]],
        }
        for recipe in RECIPES
    }
    return book | {r["name"]: {"slot": r["slot"], "origin": "own", "ingredients": r["ingredients"]} for r in state["recipes"]}


def _meal(name: str, recipe: dict[str, Any], servings: int, why: str) -> dict[str, Any]:
    return {"recipe": name, "servings": servings, "why": why, "eaten": False, "ingredients": [{**i, "instead_of": None} for i in recipe["ingredients"]]}


def propose(state: dict[str, Any], start: date, servings: int, exclusions: list[str]) -> None:
    """Fill the week. A recipe with a conflicting ingredient is left out; the rest are ordered by what is already at home, then by how
    seldom they are used, so the same input always gives the same week. A meal nothing fits stays empty and says so."""
    book = _recipes(state)
    home = {key.split("|")[0] for key, row in state["pantry"].items() if row["milli"] > 0}
    fits: dict[str, list[str]] = {slot: [] for slot in SLOTS}
    for name, recipe in book.items():
        if all(check_food(i["food"], exclusions, state["labels"])["state"] != "conflict" for i in recipe["ingredients"]):
            fits[recipe["slot"]].append(name)
    if state["week_start"] is not None:  # UC-065 item 18: the plan being replaced is kept, meals, eaten marks and shopping, not dropped
        state.setdefault("archive", []).append({"week_start": state["week_start"], "meals": state["meals"], "bought": state["bought"]})
    if state["week_start"] != start.isoformat():
        state["bought"] = {}  # last week's shopping is not assumed to be still at home
    eaten = sum(meal["eaten"] for meal in state["meals"].values())
    if eaten:  # UC-065: the owner is told how many eaten records a re-proposal moved past
        state["eaten_replaced"] = state.get("eaten_replaced", 0) + eaten
    state["week_start"], state["meals"] = start.isoformat(), {}
    used: dict[str, int] = {}
    for slot in SLOTS:
        order = {name: n for n, name in enumerate(fits[slot])}
        shared = {name: len(home & {i["food"] for i in book[name]["ingredients"]}) for name in order}
        for day in range(WEEK):
            if not order:
                continue
            name = min(order, key=lambda n: (used.get(n, 0), book[n]["origin"] != "own", -shared[n], order[n]))
            used[name] = used.get(name, 0) + 1
            why = (
                "own_recipe" if book[name]["origin"] == "own" else "uses_food_at_home" if shared[name] else "fits_your_preferences" if exclusions else "variety"
            )
            state["meals"][f"{day}:{slot}"] = _meal(name, book[name], servings, why)


def _meal_at(state: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    meal = state["meals"].get(f"{body['day']}:{body['slot']}")
    if meal is None:
        raise CoreError("not_found")
    found: dict[str, Any] = meal
    return found


def _known_unit(state: dict[str, Any], food: str) -> str | None:
    if food in FOODS:
        return str(FOODS[food]["unit"])
    return next((i["unit"] for r in state["recipes"] for i in r["ingredients"] if i["food"] == food), None)


def _swap(state: dict[str, Any], body: dict[str, Any], exclusions: list[str]) -> None:
    """Replace one ingredient of one meal. The same amount is kept unless the owner gives another; a food counted in another unit needs one."""
    meal, old, new = _meal_at(state, body), food_name(body["food"]), food_name(body["with_food"])
    row = next((i for i in meal["ingredients"] if i["food"] == old), None)
    if row is None:
        raise CoreError("not_found")
    if new == old or any(i["food"] == new for i in meal["ingredients"]):
        raise CoreError("conflict")
    if check_food(new, exclusions, state["labels"])["state"] == "conflict":
        raise CoreError("conflict")  # it breaks a preference the owner stated: nothing is changed
    unit = _known_unit(state, new) or row["unit"]
    if "amount" not in body and unit != row["unit"]:
        raise _bad()
    amount = to_milli(body["amount"]) if "amount" in body else row["milli"]
    if amount == 0:
        raise _bad()
    first = row["instead_of"] or old
    row.update(food=new, unit=unit, milli=amount, instead_of=None if first == new else first)


def _add_recipe(state: dict[str, Any], body: dict[str, Any]) -> None:
    name = " ".join(body["name"].split())
    items: list[dict[str, Any]] = []
    for raw in body["ingredients"]:
        food, amount = food_name(raw["food"]), to_milli(raw["amount"])
        unit = _known_unit(state, food) or raw["unit"]
        if amount == 0 or unit != raw["unit"] or any(i["food"] == food for i in items):
            raise _bad()
        items.append({"food": food, "unit": unit, "milli": amount})
    if not name or not items:
        raise _bad()
    state["recipes"] = [r for r in state["recipes"] if r["name"] != name]
    if len(state["recipes"]) >= MAX_RECIPES:
        raise _bad()
    state["recipes"].append({"name": name, "slot": body["slot"], "ingredients": items})


def _activity(state: dict[str, Any], body: dict[str, Any], today: date) -> None:
    if len(state["routine"]) >= MAX_ROUTINE:
        raise _bad()
    identity = f"act-{state['next']}"
    state["next"] += 1
    state["routine"].append(
        {
            "id": identity,
            "weekday": body["weekday"],
            "name": " ".join(body["name"].split()),
            "minutes": body["minutes"],
            "approved_by": body["approved_by"],
            "approved_on": today.isoformat(),
        }
    )


def _record(state: dict[str, Any], body: dict[str, Any], today: date) -> None:
    """What the owner says happened on one planned day. The planned name and minutes are kept with it, so later edits do not rewrite history."""
    on = _day(body["on"])
    found = next((a for a in state["routine"] if a["id"] == body["activity_id"]), None)
    if found is None:
        raise CoreError("not_found")
    if on.weekday() != found["weekday"] or not 0 <= (today - on).days <= LOG_BACK_DAYS:
        raise _bad()
    if body["done"] and body.get("minutes", 0) < 1:
        raise _bad()
    state["log"][f"{on.isoformat()}|{found['id']}"] = {
        "name": found["name"],
        "planned_minutes": found["minutes"],
        "done": body["done"],
        "minutes": body["minutes"] if body["done"] else 0,
    }
    dropped = len(state["log"]) - MAX_LOG
    if dropped > 0:  # UC-065: the oldest records go past the 1000-entry log; the owner is told the count
        state["log_dropped"] = state.get("log_dropped", 0) + dropped
    for key in sorted(state["log"])[:-MAX_LOG]:
        del state["log"][key]


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise _bad() from None


def _label(state: dict[str, Any], body: dict[str, Any], today: date) -> None:
    food = food_name(body["food"])
    if len(state["labels"]) >= MAX_LABELS and food not in state["labels"]:
        raise _bad()
    try:
        check_label(body["text"], list(GROUPS))
    except ValueError:
        raise _bad() from None
    state["labels"][food] = {"text": body["text"], "source": " ".join(body["source"].split()), "added_on": today.isoformat()}


def _pantry(state: dict[str, Any], body: dict[str, Any], today: date) -> None:
    food, amount = food_name(body["food"]), to_milli(body["amount"])
    if (_known_unit(state, food) or body["unit"]) != body["unit"]:
        raise _bad()
    key = f"{food}|{body['unit']}"
    if amount == 0:
        state["pantry"].pop(key, None)
        return
    if len(state["pantry"]) >= MAX_PANTRY and key not in state["pantry"]:
        raise _bad()
    state["pantry"][key] = {"milli": amount, "counted_on": today.isoformat()}


def _tick(state: dict[str, Any], body: dict[str, Any], today: date) -> None:
    key = f"{food_name(body['food'])}|{body['unit']}"
    row = next((g for g in groceries(state) if g["key"] == key), None)
    if row is None or row["needed"] == 0:
        raise CoreError("not_found")
    if body["bought"]:
        state["bought"][key] = {"milli": row["needed"], "on": today.isoformat()}
    else:
        state["bought"].pop(key, None)


def _choose(state: dict[str, Any], body: dict[str, Any], exclusions: list[str]) -> None:
    recipe = _recipes(state).get(body["recipe"])
    if recipe is None or state["week_start"] is None:
        raise CoreError("not_found")
    if any(check_food(i["food"], exclusions, state["labels"])["state"] == "conflict" for i in recipe["ingredients"]):
        raise CoreError("conflict")
    key = f"{body['day']}:{body['slot']}"
    servings = body.get("servings", state["meals"].get(key, {}).get("servings", 1))
    state["meals"][key] = _meal(body["recipe"], recipe, servings, "you_chose_it")


def _reopen(state: dict[str, Any], body: dict[str, Any]) -> None:
    """UC-065 item 18: a kept prior week becomes the current plan with its meals, eaten marks and shopping; the plan it replaces is kept in its place,
    so each week's plan exists exactly once. Its records are by date, so its adherence comes back with it."""
    target = _day(body["week_start"]).isoformat()
    if target == state["week_start"]:
        raise _bad()
    archive = state.setdefault("archive", [])
    found = next((i for i in reversed(range(len(archive))) if archive[i]["week_start"] == target), None)
    if found is None:
        raise CoreError("not_found")
    kept = archive.pop(found)
    if state["week_start"] is not None:
        archive.append({"week_start": state["week_start"], "meals": state["meals"], "bought": state["bought"]})
    state.update(week_start=kept["week_start"], meals=kept["meals"], bought=kept["bought"])


def _prepare(state: dict[str, Any], body: dict[str, Any], today: date, exclusions: list[str]) -> None:
    start = _day(body["week_start"])
    if abs((start - today).days) > PLAN_REACH_DAYS:
        raise _bad()
    propose(state, start, body["servings"], exclusions)


def change(state: dict[str, Any], body: dict[str, Any], today: date, preferences: Iterable[str]) -> None:
    """Apply one owner operation to `state`, a copy the caller stores only if this returns. An operation without a rule here is refused."""
    exclusions = [row["group"] for row in constraints(state, preferences)]
    rules: dict[str, Callable[[], None]] = {
        "propose": lambda: _prepare(state, body, today, exclusions),
        "reopen": lambda: _reopen(state, body),
        "avoid": lambda: state.update(avoid=sorted(set(body["groups"]))),
        "meal": lambda: _choose(state, body, exclusions),
        "servings": lambda: _meal_at(state, body).update(servings=body["servings"]),
        "eaten": lambda: _meal_at(state, body).update(eaten=body["eaten"]),
        "swap": lambda: _swap(state, body, exclusions),
        "label": lambda: _label(state, body, today),
        "unlabel": lambda: _forget(state, body),
        "recipe": lambda: _add_recipe(state, body),
        "pantry": lambda: _pantry(state, body, today),
        "bought": lambda: _tick(state, body, today),
        "activity": lambda: _activity(state, body, today),
        "remove_activity": lambda: state.update(routine=[a for a in state["routine"] if a["id"] != body["activity_id"]]),
        "record": lambda: _record(state, body, today),
    }
    if body["op"] not in rules:
        raise _bad()
    rules[body["op"]]()


def _forget(state: dict[str, Any], body: dict[str, Any]) -> None:
    state["labels"].pop(food_name(body["food"]), None)


def groceries(state: dict[str, Any]) -> list[dict[str, Any]]:
    """What the week needs, in thousandths: planned, less counted at home (`needed`), less checked off (`remaining`)."""
    planned: dict[str, int] = {}
    meals: dict[str, set[str]] = {}
    for meal in state["meals"].values():
        for item in meal["ingredients"]:
            key = f"{item['food']}|{item['unit']}"
            planned[key] = planned.get(key, 0) + item["milli"] * meal["servings"]
            meals.setdefault(key, set()).add(meal["recipe"])
    rows = []
    for key in sorted(planned):
        food, unit = key.split("|")
        home, bought = state["pantry"].get(key, {"milli": 0})["milli"], state["bought"].get(key, {"milli": 0})["milli"]
        needed = max(0, planned[key] - home)
        rows.append(
            {
                "key": key,
                "food": food,
                "unit": unit,
                "planned": planned[key],
                "at_home": home,
                "needed": needed,
                "bought": bought,
                "remaining": max(0, needed - bought),
                "meals": sorted(meals[key]),
            }
        )
    return rows


def _ingredient(state: dict[str, Any], meal: dict[str, Any], item: dict[str, Any], exclusions: list[str]) -> dict[str, Any]:
    taken = {i["food"] for i in meal["ingredients"]}
    known = FOODS.get(item["food"])
    offers = [
        name
        for name, other in FOODS.items()
        if known is not None
        and name not in taken
        and (other["role"], other["unit"]) == (known["role"], known["unit"])
        and check_food(name, exclusions, state["labels"])["state"] != "conflict"
    ]
    return {
        "food": item["food"],
        "unit": item["unit"],
        "per_serving": from_milli(item["milli"]),
        "amount": from_milli(item["milli"] * meal["servings"]),
        "instead_of": item["instead_of"],
        "check": check_food(item["food"], exclusions, state["labels"]),
        "swaps": offers[:MAX_ALTERNATIVES],
    }


def _progress(state: dict[str, Any], start: date | None) -> dict[str, Any]:
    """Counts of the owner's own records only. A planned day with no record is unrecorded, never counted as missed."""
    weeks: dict[str, dict[str, int]] = {}
    for key, row in state["log"].items():
        on = date.fromisoformat(key.split("|")[0])
        week = weeks.setdefault((on - timedelta(days=on.weekday())).isoformat(), {"done": 0, "not_done": 0, "minutes": 0})
        week["done" if row["done"] else "not_done"] += 1
        week["minutes"] += row["minutes"]
    logged = [] if start is None else [row for i in range(WEEK) for row in _logged(state, start + timedelta(days=i))]
    planned = 0 if start is None else len(state["routine"])  # each activity falls on one weekday, so once in any seven days
    return {
        "planned": planned,
        "done": sum(row["done"] for row in logged),
        "not_done": sum(not row["done"] for row in logged),
        "unrecorded": planned - len(logged),
        "planned_minutes": sum(a["minutes"] for a in state["routine"]) if start is not None else 0,
        "done_minutes": sum(row["minutes"] for row in logged),
        "meals_planned": len(state["meals"]),
        "meals_eaten": sum(meal["eaten"] for meal in state["meals"].values()),
        "weeks": [{"week_of": week, **weeks[week]} for week in sorted(weeks, reverse=True)[:HISTORY_WEEKS]],
        "log_dropped": state.get("log_dropped", 0),
        "eaten_replaced": state.get("eaten_replaced", 0),
        "weeks_hidden": max(0, len(weeks) - HISTORY_WEEKS),
    }


def _logged(state: dict[str, Any], on: date) -> list[dict[str, Any]]:
    live = {a["id"] for a in state["routine"]}
    return [state["log"][key] for key in state["log"] if key.startswith(on.isoformat() + "|") and key.split("|")[1] in live]


def view(state: dict[str, Any], revision: int, preferences: Iterable[str]) -> dict[str, Any]:
    """The whole workspace for the owner's page: the week, its shopping list, what is unknown, and the recorded progress."""
    rules = constraints(state, preferences)
    exclusions = [row["group"] for row in rules]
    start = None if state["week_start"] is None else date.fromisoformat(state["week_start"])
    first = start or date.min  # the range below is empty without a start
    days = []
    for number in range(WEEK if start is not None else 0):
        on = first + timedelta(days=number)
        meals = [
            {
                "slot": slot,
                "recipe": meal["recipe"],
                "servings": meal["servings"],
                "why": meal["why"],
                "eaten": meal["eaten"],
                "ingredients": [_ingredient(state, meal, item, exclusions) for item in meal["ingredients"]],
            }
            for slot in SLOTS
            if (meal := state["meals"].get(f"{number}:{slot}")) is not None
        ]
        activities = [
            {**{k: a[k] for k in ("id", "name", "minutes", "approved_by", "approved_on")}, "recorded": _recorded(state, on, a["id"])}
            for a in state["routine"]
            if a["weekday"] == on.weekday()
        ]
        days.append({"day": number, "date": on.isoformat(), "meals": meals, "activities": activities})
    shopping = [
        {**{k: row[k] for k in ("food", "unit", "meals")}, **{k: from_milli(row[k]) for k in ("planned", "at_home", "needed", "bought", "remaining")}}
        for row in groceries(state)
    ]
    foods = sorted({i["food"] for meal in state["meals"].values() for i in meal["ingredients"]})
    checks = {food: check_food(food, exclusions, state["labels"])["state"] for food in foods}
    book = _recipes(state)
    return {
        "state": "none" if start is None else "planned",
        "revision": revision,
        "week_start": state["week_start"],
        "constraints": rules,
        "avoid": list(state["avoid"]),
        "days": days,
        "empty_meals": 0 if start is None else WEEK * len(SLOTS) - len(state["meals"]),
        "shopping": shopping,
        "unknown_labels": [food for food in foods if checks[food] == "unknown"],
        "conflicts": [food for food in foods if checks[food] == "conflict"],
        "suitability_confirmed": False,
        "labels": [{"food": food, "source": row["source"], "added_on": row["added_on"]} for food, row in sorted(state["labels"].items())],
        "pantry": [
            {"food": key.split("|")[0], "unit": key.split("|")[1], "amount": from_milli(row["milli"]), "counted_on": row["counted_on"]}
            for key, row in sorted(state["pantry"].items())
        ],
        "recipes": [
            {
                "name": name,
                "slot": recipe["slot"],
                "origin": recipe["origin"],
                "fits": all(check_food(i["food"], exclusions, state["labels"])["state"] != "conflict" for i in recipe["ingredients"]),
            }
            for name, recipe in sorted(book.items())
        ],
        "routine": [dict(a) for a in state["routine"]],
        "progress": _progress(state, start),
    }


def _recorded(state: dict[str, Any], on: date, identity: str) -> dict[str, Any] | None:
    row = state["log"].get(f"{on.isoformat()}|{identity}")
    return None if row is None else {"done": row["done"], "minutes": row["minutes"]}
