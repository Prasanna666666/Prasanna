"""UC-065 portable model preparation and exact durable weekly revision controls, using synthetic data only."""

from __future__ import annotations

import hashlib
import re
from datetime import date

import atlas_week_web
import pytest
from test_household_workspace import MONDAY, form_of, say_vegetarian, web  # noqa: F401

from atlas_core import meal_week
from atlas_core.errors import CoreError
from atlas_core.gate import ModelAnswer

TODAY = date(2026, 12, 21)
GOAL = {"goal_id": "meal-goal-0001", "version": 1, "text": "Prepare a varied vegetable-based week."}
OTHER = {"goal_id": "other-goal-0001", "version": 1, "text": "Unrelated synthetic job goal."}


def _change(state, op, **fields):
    meal_week.change(state, {"op": op, **fields}, TODAY, ["I am vegetarian"], goals=[GOAL, OTHER])


def test_local_recipe_choice_uses_only_the_selected_goal_and_keeps_amounts_deterministic():
    state = meal_week.empty()
    calls = []

    def prepare(text, digest, question, current):
        calls.append(text)
        assert current() and digest == hashlib.sha256(text.encode()).hexdigest()
        assert GOAL["text"] in text and OTHER["text"] not in text
        assert "chicken thighs" not in text and "salmon fillet" not in text
        identity = re.search(r"^(recipe-\d+): .*", text, re.M).group(1)
        return {"status": "verified_quotes", "original_sha256": digest, "quotes": [identity]}

    meal_week.change(
        state,
        {"op": "propose", "week_start": TODAY.isoformat(), "servings": 2, "use_model": True, "goal_id": GOAL["goal_id"], "goal_version": 1},
        TODAY,
        ["I am vegetarian"],
        goals=[GOAL, OTHER],
        prepare=prepare,
    )
    view = meal_week.view(state, 1, ["I am vegetarian"], goals=[GOAL, OTHER])
    assert len(calls) == 1 and view["preparation"]["method"] == "local_model"
    assert view["preparation"]["goal"] == GOAL and state["preparation"]["goal"] == {"goal_id": GOAL["goal_id"], "version": 1}
    selected = view["preparation"]["recipes"][0]
    assert any(m["recipe"] == selected and m["why"] == "local_model_choice" for day in view["days"] for m in day["meals"])
    assert view["conflicts"] == [] and view["suitability_confirmed"] is False
    assert {row["food"] for row in view["shopping"]} == {item["food"] for day in view["days"] for meal in day["meals"] for item in meal["ingredients"]}
    stale = meal_week.view(state, 1, ["I am vegetarian"], goals=[{**GOAL, "version": 2}, OTHER])
    assert stale["preparation"]["goal"] is None and not stale["preparation"]["goal_current"]
    assert GOAL["text"] not in str(state["preparation"])


def test_unverified_model_choice_has_a_labelled_rules_fallback():
    state = meal_week.empty()
    meal_week.change(
        state,
        {"op": "propose", "week_start": TODAY.isoformat(), "servings": 1, "use_model": True},
        TODAY,
        ["I am vegetarian"],
        prepare=lambda *args: {"status": "verified_quotes", "original_sha256": args[1], "quotes": ["invented-recipe"]},
    )
    view = meal_week.view(state, 1, ["I am vegetarian"])
    assert view["preparation"]["method"] == "invalid_choice" and view["preparation"]["recipes"] == []
    assert view["conflicts"] == [] and not any(m["why"] == "local_model_choice" for day in view["days"] for m in day["meals"])


def test_same_week_archive_reopen_keeps_eaten_meals_and_approved_activity_snapshot():
    state = meal_week.empty()
    _change(state, "propose", week_start=TODAY.isoformat(), servings=2)
    _change(state, "activity", weekday=0, name="Synthetic walk", minutes=20, approved_by="practitioner", approved=True)
    _change(state, "record", activity_id="act-1", on=TODAY.isoformat(), done=True, minutes=15)
    _change(state, "eaten", day=0, slot="dinner", eaten=True)
    old = meal_week.view(state, 1, ["I am vegetarian"])
    _change(state, "propose", week_start=TODAY.isoformat(), servings=1)
    archive = meal_week.view(state, 2, ["I am vegetarian"])["archive"]
    assert len(archive) == 1 and archive[0]["meals_eaten"] == 1
    _change(state, "reopen", archive_id=archive[0]["archive_id"])
    view = meal_week.view(state, 3, ["I am vegetarian"])
    assert view["days"] == old["days"] and view["progress"]["done_minutes"] == 15
    assert view["archive"][0]["archive_id"] != archive[0]["archive_id"]
    assert view["archive"][0]["meals_eaten"] == 0
    assert "Open this revision" in atlas_week_web.render(view, TODAY)
    _change(state, "servings", day=0, slot="dinner", servings=3)
    updated = meal_week.view(state, 4, ["I am vegetarian"])
    assert updated["progress"]["meals_eaten"] == 0 and any(row["meals_eaten"] == 1 for row in updated["archive"])


def test_archive_refuses_destruction_when_the_retention_limit_is_reached():
    state = meal_week.empty()
    _change(state, "propose", week_start=TODAY.isoformat(), servings=1)
    sample = {"week_start": TODAY.isoformat(), "meals": {}, "bought": {}}
    state["archive"] = [{**sample, "archive_id": n + 1} for n in range(meal_week.MAX_ARCHIVE)]
    with pytest.raises(CoreError):
        _change(state, "propose", week_start=TODAY.isoformat(), servings=2)
    assert len(state["archive"]) == meal_week.MAX_ARCHIVE and next(iter(state["meals"].values()))["servings"] == 1


def test_normal_week_model_preparation_and_same_week_reopening_survive_restart(web):  # noqa: F811
    """Actual ordinary HTTP Handler, signed Core, real local gateway and synthetic runtime output, not model quality qualification."""
    say_vegetarian(web)
    web.link.post("/v1/memory/remember", {"text": GOAL["text"], "category": "goal"})
    web.link.post("/v1/memory/remember", {"text": OTHER["text"], "category": "goal"})
    selected = next(goal for goal in web.week()["goals"] if goal["text"] == GOAL["text"])
    calls = []

    def complete(model_id, context, max_context, should_stop=lambda: False, max_new_tokens=None):
        calls.append(context)
        for passage in context.passages:
            match = re.search(r"recipe-\d{3}", passage["text"])
            if match:
                quote = match.group()
                return ModelAnswer(quote, ({"evidence": passage["evidence"], "quote": quote},))
        return ModelAnswer("No selection")

    web.world.runtime.complete = complete
    page = web.get("/week")
    assert "Use your local model" in page and GOAL["text"] in page
    page = web.post(
        "/week/propose",
        **form_of(page, "/week/propose"),
        week_start=MONDAY.isoformat(),
        servings=2,
        use_model=1,
        goal_hint=f"{selected['goal_id']}|{selected['version']}",
    )
    plan = web.week()
    assert calls and plan["preparation"]["method"] == "local_model" and "Local model favoured eligible recipes" in page
    assert plan["preparation"]["goal"] == selected and plan["conflicts"] == []
    assert OTHER["text"] not in str([passage for context in calls for passage in context.passages])
    web.change("eaten", day=0, slot="dinner", eaten=1)
    web.change("propose", week_start=MONDAY.isoformat(), servings=1)
    prior = web.week()["archive"][-1]
    assert prior["meals_eaten"] == 1
    page = web.get("/week")
    assert "Earlier meal plans" in page and "Open this revision" in page
    web.post("/week/reopen", **form_of(page, "/week/reopen", f"value='{prior['archive_id']}'"))
    assert web.week()["progress"]["meals_eaten"] == 1 and web.week()["preparation"]["method"] == "local_model"
    before = web.week()
    web.restart()
    assert web.week() == before and web.world.sent == []


@pytest.mark.parametrize("text", ["1.0000000000000000000000000000001", "2.0000000000000000000000000000000001", "NaN", "Infinity"])
def test_an_amount_beyond_exact_decimal_precision_is_refused_not_rounded(text):
    # Decimal arithmetic at the default 28-digit precision would round these onto a whole gram; the input is not exact.
    with pytest.raises(CoreError):
        meal_week.to_milli(text)


def test_exact_decimal_amounts_still_convert_to_milli_units():
    assert meal_week.to_milli("112.5") == 112500 and meal_week.to_milli("1e3") == 1_000_000
    assert meal_week.to_milli(2) == 2000
    with pytest.raises(CoreError):
        meal_week.to_milli(2.5)  # a float is not an exact amount


@pytest.mark.parametrize("servings", [0, -1, meal_week.MAX_SERVINGS + 1, True, "2", 2.5, None])
def test_servings_outside_the_bound_are_refused_before_any_change(servings):
    state = meal_week.empty()
    _change(state, "propose", week_start=TODAY.isoformat(), servings=2)
    before = repr(state)
    with pytest.raises(CoreError):
        _change(state, "servings", day=0, slot="dinner", servings=servings)
    with pytest.raises(CoreError):
        _change(state, "propose", week_start=TODAY.isoformat(), servings=servings)
    assert repr(state) == before


def test_servings_at_the_bound_are_accepted():
    state = meal_week.empty()
    _change(state, "propose", week_start=TODAY.isoformat(), servings=meal_week.MAX_SERVINGS)
    _change(state, "servings", day=0, slot="dinner", servings=1)
    assert state["meals"]["0:dinner"]["servings"] == 1
