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

import copy
import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, localcontext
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
MAX_AMOUNT_TEXT = 64  # longest accepted amount text; with twice that working precision every such value is exact
MAX_NAME = 60
MAX_LABELS, MAX_RECIPES, MAX_PANTRY, MAX_ROUTINE, MAX_LOG = 100, 60, 200, 21, 1000
MAX_ALTERNATIVES = 12
MAX_QUOTED = 200
HISTORY_WEEKS = 8
MAX_ARCHIVE = 256
MAX_GOALS = 50
MAX_MODEL_RECIPES = 80
MAX_MODEL_TEXT = 12_000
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
    """Return a blank meal-week state with no start date and no avoided groups."""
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
        "archive_next": 1,
        "next": 1,
    }


def _bad() -> CoreError:
    return CoreError("invalid_request")


def food_name(raw: str) -> str:
    """Normalise a food name to lower-case single-spaced text, rejecting names that are empty, long or unsafe."""
    name = " ".join(unicodedata.normalize("NFC", raw).lower().split())
    if not 1 <= len(name) <= MAX_NAME or "|" in name or not name.isprintable():
        raise _bad()
    return name


def to_milli(text: str) -> int:
    """Exact conversion: the input is refused rather than rounded if its digits do not fit the working precision."""
    if type(text) is int:
        text = str(text)
    if type(text) is not str or len(text) > MAX_AMOUNT_TEXT:
        raise _bad()
    try:
        with localcontext() as context:
            context.prec = MAX_AMOUNT_TEXT * 2
            value = Decimal(text) * MILLI
    except (InvalidOperation, ValueError):
        raise _bad() from None
    if not value.is_finite() or value != value.to_integral_value() or not 0 <= value <= MAX_MILLI:
        raise _bad()
    return int(value)


def servings_count(value: Any) -> int:
    """Whole servings from 1 to MAX_SERVINGS; booleans, strings and fractions are not servings."""
    if type(value) is not int or not 1 <= value <= MAX_SERVINGS:
        raise _bad()
    return value


def from_milli(value: int) -> str:
    """Format a value held in thousandths as a decimal string, dropping trailing zeros."""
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
    """Combine the saved preference constraints with the groups the owner has chosen to avoid."""
    saved = saved_constraints(preferences)
    known = {row["group"] for row in saved}
    return saved + [{"group": group, "from": "chosen", "words": ""} for group in state["avoid"] if group not in known]


def _food_result(state: str, basis: str, terms: Iterable[str] = ()) -> dict[str, Any]:
    return {"state": state, "basis": basis, "terms": sorted(set(terms))}


def _matched_terms(matches: list[dict[str, Any]]) -> Iterable[str]:
    return (term for match in matches for term in match["terms"])


def _no_conflict(known: dict[str, Any] | None, label: dict[str, Any] | None) -> dict[str, Any]:
    if label is not None:
        return _food_result("no_match", "label")
    if known is not None and not known["packaged"]:
        return _food_result("no_match", "food_type")
    return _food_result("unknown", "no_label")


def check_food(food: str, exclusions: list[str], labels: dict[str, Any]) -> dict[str, Any]:
    """What is known about one food against the exclusions, and from what. It never says that a food is suitable."""
    if not exclusions:
        return _food_result("not_checked", "none")
    known, label = FOODS.get(food), labels.get(food)
    if label is not None and (matched := check_label(label["text"], exclusions)["matches"]):
        return _food_result("conflict", "label", _matched_terms(matched))
    if known is not None and (hits := set(known["groups"]) & set(exclusions)):
        return _food_result("conflict", "food_type", hits)
    if known is None and (named := check_label(food, exclusions)["matches"]):
        return _food_result("conflict", "food_name", _matched_terms(named))
    return _no_conflict(known, label)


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


def _archive(state: dict[str, Any]) -> None:
    """Archive a complete immutable revision; refuse at the limit rather than silently deleting history."""
    if state["week_start"] is None:
        return
    archive = state.setdefault("archive", [])
    if len(archive) >= MAX_ARCHIVE:
        raise _bad()
    for entry, row in zip(archive, _archive_rows(state), strict=True):
        entry.setdefault("archive_id", row["archive_id"])
    identity = max(state.get("archive_next", 1), max((entry["archive_id"] for entry in archive), default=0) + 1)
    while any(entry.get("archive_id") == identity for entry in archive):
        identity += 1
    state["archive_next"] = identity + 1
    archive.append(
        {
            "archive_id": identity,
            "week_start": state["week_start"],
            "meals": copy.deepcopy(state["meals"]),
            "bought": copy.deepcopy(state["bought"]),
            "routine": copy.deepcopy(state.get("week_routine", state["routine"])),
            "log": copy.deepcopy(_week_records(state)),
            "preparation": copy.deepcopy(state.get("preparation")),
        }
    )


def _archive_rows(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Legacy rows receive deterministic ids before their first mutation."""
    rows = state.get("archive", [])
    used = {entry.get("archive_id") for entry in rows if entry.get("archive_id") is not None}
    next_id = max({0, *used}) + 1
    result = []
    for entry in rows:
        identity = entry.get("archive_id")
        if identity is None:
            identity = next_id
            next_id += 1
        result.append(
            {
                "archive_id": identity,
                "week_start": entry["week_start"],
                "meals_planned": len(entry["meals"]),
                "meals_eaten": sum(meal["eaten"] for meal in entry["meals"].values()),
            }
        )
    return result


def _model_prompt_text(
    state: dict[str, Any],
    book: dict[str, Any],
    rules: list[dict[str, str]],
    goal: dict[str, Any] | None,
    ids: dict[str, str],
) -> str:
    """The text the model reads: the owner's goal, the dietary exclusions and each candidate recipe id with its ingredient checks."""
    lines = ["Owner-selected goal: " + goal["text"]] if goal is not None else []
    lines += ["Dietary exclusion: " + row["group"] + (": " + row["words"] if row["words"] else "") for row in rules]
    for identity, name in ids.items():
        recipe = book[name]
        foods = [i["food"] for i in recipe["ingredients"]]
        checks = [f"{food} ({check_food(food, [r['group'] for r in rules], state['labels'])['state']})" for food in foods]
        lines.append(f"{identity}: {name} | {recipe['slot']} | {', '.join(checks)}")
    return "\n".join(lines)


def _verified_picks(answer: dict[str, Any], digest: str, ids: dict[str, str]) -> list[str] | None:
    """The recipe ids the model quoted, when its answer verifies against the exact text sent and every id is a candidate; else None."""
    picks = answer.get("quotes", [])
    if (
        answer.get("status") != "verified_quotes"
        or answer.get("original_sha256") != digest
        or not isinstance(picks, list)
        or not picks
        or not all(isinstance(pick, str) and pick in ids for pick in picks)
    ):
        return None
    return picks


def _model_choices(
    state: dict[str, Any],
    book: dict[str, Any],
    fits: dict[str, list[str]],
    rules: list[dict[str, str]],
    goal: dict[str, Any] | None,
    prepare: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]] | None,
    owner_active: Callable[[], bool],
) -> tuple[set[str], str]:
    """The local model may choose only explicitly eligible catalog ids. Quantities, exclusions and activity remain ordinary code."""
    if prepare is None:
        return set(), "model_unavailable"
    names = [name for slot in SLOTS for name in fits[slot]]
    if not names or len(names) > MAX_MODEL_RECIPES:
        return set(), "candidate_limit"
    ids = {f"recipe-{i + 1:03d}": name for i, name in enumerate(names)}
    text = _model_prompt_text(state, book, rules, goal, ids)
    if len(text) > MAX_MODEL_TEXT:
        return set(), "candidate_limit"
    digest = hashlib.sha256(text.encode()).hexdigest()
    try:
        answer = prepare(
            text,
            digest,
            "Choose existing recipe ids to favour for this owner's week, with variety. Quote only recipe ids exactly. "
            "Do not prescribe activity, infer nutrition values or invent meals, quantities or safety claims.",
            owner_active,
        )
    except CoreError:
        return set(), "model_unavailable"
    picks = _verified_picks(answer, digest, ids)
    if picks is None:
        return set(), "invalid_choice"
    if not owner_active():
        raise CoreError("source_denied")
    return {ids[pick] for pick in picks}, "local_model"


def _fitting_recipes(state: dict[str, Any], book: dict[str, Any], exclusions: list[str]) -> dict[str, list[str]]:
    """Recipe names per slot whose ingredients do not conflict with the exclusions."""
    fits: dict[str, list[str]] = {slot: [] for slot in SLOTS}
    for name, recipe in book.items():
        if all(check_food(i["food"], exclusions, state["labels"])["state"] != "conflict" for i in recipe["ingredients"]):
            fits[recipe["slot"]].append(name)
    return fits


def _start_week(state: dict[str, Any], start: date, goal: dict[str, Any] | None, method: str, picks: Any) -> None:
    _archive(state)
    if state["week_start"] != start.isoformat():
        state["bought"] = {}
    eaten = sum(meal["eaten"] for meal in state["meals"].values())
    if eaten:
        state["eaten_replaced"] = state.get("eaten_replaced", 0) + eaten
    state["week_start"], state["meals"] = start.isoformat(), {}
    state["week_routine"] = copy.deepcopy(state["routine"])
    state["week_log"] = {}
    state["preparation"] = {"method": method, "goal": {"goal_id": goal["goal_id"], "version": goal["version"]} if goal else None, "recipes": sorted(picks)}


def _meal_reason(name: str, book: dict[str, Any], picks: Any, shared: int, exclusions: list[str]) -> str:
    return (
        "local_model_choice"
        if name in picks
        else "own_recipe"
        if book[name]["origin"] == "own"
        else "uses_food_at_home"
        if shared
        else "fits_your_preferences"
        if exclusions
        else "variety"
    )


def _place_week(
    state: dict[str, Any],
    book: dict[str, Any],
    fits: dict[str, list[str]],
    picks: Any,
    home: set[str],
    servings: int,
    exclusions: list[str],
) -> None:
    used: dict[str, int] = {}
    for slot in SLOTS:
        order = {name: n for n, name in enumerate(fits[slot])}
        shared = {name: len(home & {i["food"] for i in book[name]["ingredients"]}) for name in order}
        for day in range(WEEK):
            if not order:
                continue
            name = min(order, key=lambda n: (used.get(n, 0), n not in picks, book[n]["origin"] != "own", -shared[n], order[n]))
            used[name] = used.get(name, 0) + 1
            why = _meal_reason(name, book, picks, shared[name], exclusions)
            state["meals"][f"{day}:{slot}"] = _meal(name, book[name], servings, why)


def propose(  # noqa: PLR0913 - explicit plan inputs, checked model and owner authority
    state: dict[str, Any],
    start: date,
    servings: int,
    exclusions: list[str],
    *,
    rules: list[dict[str, str]] | None = None,
    goal: dict[str, Any] | None = None,
    prepare: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]] | None = None,
    owner_active: Callable[[], bool] = lambda: True,
) -> None:
    """Use a checked local model to favour eligible recipes; a labelled deterministic fallback remains useful without a model."""
    book = _recipes(state)
    home = {key.split("|")[0] for key, row in state["pantry"].items() if row["milli"] > 0}
    fits = _fitting_recipes(state, book, exclusions)
    picks, method = _model_choices(state, book, fits, rules or [{"group": group, "words": ""} for group in exclusions], goal, prepare, owner_active)
    _start_week(state, start, goal, method, picks)
    _place_week(state, book, fits, picks, home, servings, exclusions)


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
    if state["week_start"] is not None:
        state.setdefault("week_routine", copy.deepcopy(state["routine"][:-1])).append(copy.deepcopy(state["routine"][-1]))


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
    start = _day(state["week_start"]) if state["week_start"] else None
    if start is not None and 0 <= (on - start).days < WEEK:
        state.setdefault("week_log", {})[f"{on.isoformat()}|{found['id']}"] = copy.deepcopy(state["log"][f"{on.isoformat()}|{found['id']}"])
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
    """Reopen one explicitly chosen historical revision, including a revision on the same calendar week."""
    archive = state.setdefault("archive", [])
    for entry, row in zip(archive, _archive_rows(state), strict=True):
        entry.setdefault("archive_id", row["archive_id"])
    requested = body.get("archive_id")
    if requested is not None:
        matches = [i for i, entry in enumerate(archive) if entry["archive_id"] == requested]
    else:
        target = _day(body["week_start"]).isoformat()
        if target == state["week_start"]:
            raise _bad()
        matches = [i for i, entry in enumerate(archive) if entry["week_start"] == target]
    if not matches:
        raise CoreError("not_found")
    if len(matches) != 1:
        raise CoreError("conflict")
    kept = archive.pop(matches[0])
    _archive(state)
    state.update(
        week_start=kept["week_start"],
        meals=kept["meals"],
        bought=kept["bought"],
        week_routine=kept.get("routine", copy.deepcopy(state["routine"])),
        week_log=kept.get("log", {}),
        preparation=kept.get("preparation"),
    )


def _prepare(
    state: dict[str, Any],
    body: dict[str, Any],
    today: date,
    rules: list[dict[str, str]],
    goals: Iterable[dict[str, Any]],
    prepare: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]] | None,
    owner_active: Callable[[], bool],
) -> None:
    start = _day(body["week_start"])
    if abs((start - today).days) > PLAN_REACH_DAYS:
        raise _bad()
    goal = None
    if "goal_id" in body:
        goal = next((g for g in goals if g["goal_id"] == body["goal_id"] and g["version"] == body.get("goal_version")), None)
        if goal is None:
            raise CoreError("conflict")
    propose(
        state,
        start,
        body["servings"],
        [row["group"] for row in rules],
        rules=rules,
        goal=goal,
        prepare=prepare if body.get("use_model") else None,
        owner_active=owner_active,
    )
    if not body.get("use_model"):
        state["preparation"]["method"] = "not_requested"


def _amend_meal(state: dict[str, Any], body: dict[str, Any], action: Callable[[], None]) -> None:
    """Changing an eaten meal keeps the previous plan and its adherence; the revised meal is not presumed eaten."""
    meal = state["meals"].get(f"{body['day']}:{body['slot']}")
    if meal is not None and meal["eaten"]:
        _archive(state)
    action()
    updated = _meal_at(state, body)
    if body["op"] != "eaten" and meal is not None and meal["eaten"]:
        updated["eaten"] = False


def _remove_activity(state: dict[str, Any], body: dict[str, Any]) -> None:
    if not any(a["id"] == body["activity_id"] for a in state["routine"]):
        raise CoreError("not_found")
    if state["week_start"] is not None:
        _archive(state)
        state["week_routine"] = [a for a in state.get("week_routine", state["routine"]) if a["id"] != body["activity_id"]]
    state["routine"] = [a for a in state["routine"] if a["id"] != body["activity_id"]]


def change(
    state: dict[str, Any],
    body: dict[str, Any],
    today: date,
    preferences: Iterable[str],
    *,
    goals: Iterable[dict[str, Any]] = (),
    prepare: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]] | None = None,
    owner_active: Callable[[], bool] = lambda: True,
) -> None:
    """Apply one owner operation to a copy; caller commits it only if current owner and source/goal state still stand."""
    current_rules = constraints(state, preferences)
    exclusions = [row["group"] for row in current_rules]
    rules: dict[str, Callable[[], None]] = {
        "propose": lambda: _prepare(state, body, today, current_rules, goals, prepare, owner_active),
        "reopen": lambda: _reopen(state, body),
        "avoid": lambda: state.update(avoid=sorted(set(body["groups"]))),
        "meal": lambda: _amend_meal(state, body, lambda: _choose(state, body, exclusions)),
        "servings": lambda: _amend_meal(state, body, lambda: _meal_at(state, body).update(servings=body["servings"])),
        "eaten": lambda: _amend_meal(state, body, lambda: _meal_at(state, body).update(eaten=body["eaten"])),
        "swap": lambda: _amend_meal(state, body, lambda: _swap(state, body, exclusions)),
        "label": lambda: _label(state, body, today),
        "unlabel": lambda: _forget(state, body),
        "recipe": lambda: _add_recipe(state, body),
        "pantry": lambda: _pantry(state, body, today),
        "bought": lambda: _tick(state, body, today),
        "activity": lambda: _activity(state, body, today),
        "remove_activity": lambda: _remove_activity(state, body),
        "record": lambda: _record(state, body, today),
    }
    if body["op"] not in rules:
        raise _bad()
    if "servings" in body:
        servings_count(body["servings"])  # checked before any copy of the plan is changed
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
    routine = state.get("week_routine", state["routine"])
    planned = 0 if start is None else len(routine)  # each activity falls on one weekday, so once in any seven days
    return {
        "planned": planned,
        "done": sum(row["done"] for row in logged),
        "not_done": sum(not row["done"] for row in logged),
        "unrecorded": planned - len(logged),
        "planned_minutes": sum(a["minutes"] for a in routine) if start is not None else 0,
        "done_minutes": sum(row["minutes"] for row in logged),
        "meals_planned": len(state["meals"]),
        "meals_eaten": sum(meal["eaten"] for meal in state["meals"].values()),
        "weeks": [{"week_of": week, **weeks[week]} for week in sorted(weeks, reverse=True)[:HISTORY_WEEKS]],
        "log_dropped": state.get("log_dropped", 0),
        "eaten_replaced": state.get("eaten_replaced", 0),
        "weeks_hidden": max(0, len(weeks) - HISTORY_WEEKS),
    }


def _week_records(state: dict[str, Any]) -> dict[str, Any]:
    start = state.get("week_start")
    if start is None:
        return {}
    dates = {(_day(start) + timedelta(days=day)).isoformat() for day in range(WEEK)}
    return {key: row for key, row in (state["log"] | state.get("week_log", {})).items() if key.split("|")[0] in dates}


def _logged(state: dict[str, Any], on: date) -> list[dict[str, Any]]:
    live = {a["id"] for a in state.get("week_routine", state["routine"])}
    records = state["log"] | state.get("week_log", {})
    return [records[key] for key in records if key.startswith(on.isoformat() + "|") and key.split("|")[1] in live]


def _day_view(state: dict[str, Any], number: int, on: date, exclusions: list[str]) -> dict[str, Any]:
    """One day of the week: its planned meals in slot order and the routine activities that fall on its weekday."""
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
        for a in state.get("week_routine", state["routine"])
        if a["weekday"] == on.weekday()
    ]
    return {"day": number, "date": on.isoformat(), "meals": meals, "activities": activities}


def _shopping_view(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The shopping list rows with their planned, home, needed, bought and remaining amounts in whole units."""
    return [
        {**{k: row[k] for k in ("food", "unit", "meals")}, **{k: from_milli(row[k]) for k in ("planned", "at_home", "needed", "bought", "remaining")}}
        for row in groceries(state)
    ]


def _week_start(state: dict[str, Any]) -> date | None:
    return None if state["week_start"] is None else date.fromisoformat(state["week_start"])


def _week_days(state: dict[str, Any], start: date | None, exclusions: list[str]) -> list[dict[str, Any]]:
    first = start or date.min  # the range below is empty without a start
    return [_day_view(state, number, first + timedelta(days=number), exclusions) for number in range(WEEK if start is not None else 0)]


def _check_summary(foods: list[str], checks: dict[str, str]) -> tuple[list[str], list[str]]:
    return [food for food in foods if checks[food] == "unknown"], [food for food in foods if checks[food] == "conflict"]


def _labels_view(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"food": food, "source": row["source"], "added_on": row["added_on"], "text": row["text"]} for food, row in sorted(state["labels"].items())]


def _pantry_view(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"food": key.split("|")[0], "unit": key.split("|")[1], "amount": from_milli(row["milli"]), "counted_on": row["counted_on"]}
        for key, row in sorted(state["pantry"].items())
    ]


def _recipes_view(state: dict[str, Any], book: dict[str, Any], exclusions: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "slot": recipe["slot"],
            "origin": recipe["origin"],
            "fits": all(check_food(i["food"], exclusions, state["labels"])["state"] != "conflict" for i in recipe["ingredients"]),
        }
        for name, recipe in sorted(book.items())
    ]


def view(state: dict[str, Any], revision: int, preferences: Iterable[str], *, goals: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """The whole workspace for the owner's page: the week, its shopping list, what is unknown, and the recorded progress."""
    available_goals = list(goals)[:MAX_GOALS]
    rules = constraints(state, preferences)
    exclusions = [row["group"] for row in rules]
    start = _week_start(state)
    days = _week_days(state, start, exclusions)
    shopping = _shopping_view(state)
    foods = sorted({i["food"] for meal in state["meals"].values() for i in meal["ingredients"]})
    checks = {food: check_food(food, exclusions, state["labels"])["state"] for food in foods}
    book = _recipes(state)
    unknown, conflicts = _check_summary(foods, checks)
    return {
        "state": "none" if start is None else "planned",
        "revision": revision,
        "week_start": state["week_start"],
        "constraints": rules,
        "avoid": list(state["avoid"]),
        "days": days,
        "empty_meals": 0 if start is None else WEEK * len(SLOTS) - len(state["meals"]),
        "shopping": shopping,
        "unknown_labels": unknown,
        "conflicts": conflicts,
        "suitability_confirmed": False,
        "labels": _labels_view(state),
        "pantry": _pantry_view(state),
        "recipes": _recipes_view(state, book, exclusions),
        "routine": [dict(a) for a in state["routine"]],
        "progress": _progress(state, start),
        "archive": _archive_rows(state),
        "goals": available_goals,
        "preparation": _preparation_view(state, available_goals),
    }


def _preparation_view(state: dict[str, Any], goals: list[dict[str, Any]]) -> dict[str, Any] | None:
    saved = state.get("preparation")
    if saved is None:
        return None
    goal = saved.get("goal")
    selected = None if goal is None else next((g for g in goals if g["goal_id"] == goal["goal_id"] and g["version"] == goal["version"]), None)
    return {**saved, "goal_current": goal is None or selected is not None, "goal": selected}


def _recorded(state: dict[str, Any], on: date, identity: str) -> dict[str, Any] | None:
    key = f"{on.isoformat()}|{identity}"
    row = state.get("week_log", {}).get(key, state["log"].get(key))
    return None if row is None else {"done": row["done"], "minutes": row["minutes"]}
