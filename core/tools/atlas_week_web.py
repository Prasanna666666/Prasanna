"""UC-065: the weekly meals and activity page (`/week`).

The Core prepares the week, checks foods against the owner's preferences and does every sum; this page only shows its answer and sends one
owner change at a time through the signed link. Every form names the revision it was drawn from, so an old tab cannot undo a newer change.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from html import escape
from typing import Any
from urllib.parse import quote

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS

from atlas_core.meal_week import MAX_ARCHIVE

ROUTE = "/week"
WEEK_API = "/v1/household/week"
MAX_FORM = 24 * 1024
GROUP_WORDS = {"meat": "Meat", "fish": "Fish", "dairy": "Dairy", "eggs": "Eggs", "mushrooms": "Mushrooms"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SLOTS = ("breakfast", "lunch", "dinner")
UNITS = ("g", "ml", "piece")
WHY = {
    "own_recipe": "Your own recipe",
    "uses_food_at_home": "Uses food you have at home",
    "fits_your_preferences": "No conflict found with your preferences",
    "variety": "For variety",
    "you_chose_it": "You chose it",
    "local_model_choice": "Selected by your local model from eligible recipes",
}
OPS = frozenset(
    {
        "propose", "reopen", "avoid", "meal", "servings", "eaten", "swap", "label", "unlabel", "recipe", "pantry", "bought", "activity", "remove_activity", "record",
    }
)  # fmt: skip
WHOLE = frozenset({"revision", "servings", "day", "minutes", "weekday", "archive_id"})
FLAGS = frozenset({"eaten", "bought", "done", "approved", "use_model"})
_INGREDIENT = re.compile(r"\s*([^,|]{1,60}?)\s*,\s*([0-9]{1,6}(?:\.[0-9]{1,3})?)\s*(g|ml|piece|pieces)\s*")
REFUSED = {
    "conflict": "Nothing was changed. Either this page was out of date, or the food conflicts with a preference you gave. The current plan is shown.",
    "invalid_request": "Nothing was changed. Check the amount, date, unit or preserved history limit before trying again.",
    "not_found": "Nothing was changed. That part of the plan is no longer there.",
}
DONE = {
    "propose": "Your week is ready. Review and change anything you like.",
    "reopen": "A preserved revision is open. The plan it replaced is kept in history.",
    "avoid": "Saved what to leave out. Prepare the week again to replace meals that conflict.",
    "meal": "Meal changed, and the shopping amounts with it.",
    "servings": "Servings changed, and the shopping amounts with them.",
    "eaten": "Recorded.",
    "swap": "Swapped, and the shopping amounts updated.",
    "label": "Label saved and checked.",
    "unlabel": "Label removed.",
    "recipe": "Recipe saved. It is used first when you prepare a week.",
    "pantry": "Food at home saved, and taken off the shopping amounts.",
    "bought": "Shopping list updated.",
    "activity": "Added to your approved routine.",
    "remove_activity": "Removed from the routine. What you recorded stays in your progress.",
    "record": "Progress recorded.",
}
PAGE_CSS = """
.week-days{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(250px,1fr);gap:12px;overflow-x:auto;padding:4px 2px 14px;margin:12px 0}
.week-day{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px 14px 6px;align-self:start}
.week-day>h3{margin:0 0 6px}
.week-day h4{margin:0;font-size:.8rem;font-weight:600;color:var(--muted)}
.meal{border-top:1px solid var(--line);padding:10px 0}
.meal>details>summary{cursor:pointer;font-weight:650}
.meal.ate>details>summary{color:var(--muted)}
.meal form,.grocery form,.acts form{margin:8px 0;gap:8px}
.meal ul>li{border-top:1px dashed var(--line);padding-top:8px}
.meal input,.meal select,.meal button{min-height:38px;padding:7px 10px;font-size:.88rem}
.badge{display:inline-block;padding:1px 9px;border-radius:999px;font-size:.76rem;font-weight:650;background:var(--surface-2);color:var(--ink)}
.badge.warn{background:transparent;border:1px solid var(--warn);color:var(--warn)}
.badge.stop{background:transparent;border:1px solid var(--danger);color:var(--danger)}
.grocery{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:0 28px;margin:8px 0}
.grocery>li{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;margin:0;padding:8px 0;border-top:1px solid var(--line)}
.grocery>li>span{flex:1 1 220px}
.grocery>li.got>span b{text-decoration:line-through;color:var(--muted)}
.meter{height:10px;border-radius:999px;background:var(--surface-2);overflow:hidden;margin:8px 0}
.meter>i{display:block;height:100%;background:var(--accent)}
"""


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _form(op: str, revision: int, inner: str, **hidden: object) -> str:
    fields = "".join(f"<input type='hidden' name='{k}' value='{_e(v)}'>" for k, v in {"revision": revision, **hidden}.items())
    return f"<form method='post' action='{ROUTE}/{op}'>{fields}{inner}</form>"


def _options(values: Any, chosen: object = None) -> str:
    return "".join(f"<option value='{_e(v)}'{' selected' if v == chosen else ''}>{_e(words)}</option>" for v, words in values)


def amount(value: str, unit: str) -> str:
    """Format a quantity with its unit, using the plural form for pieces."""
    return f"{value} {unit if unit != 'piece' else 'piece' if value == '1' else 'pieces'}"


def _check(row: dict[str, Any]) -> str:
    """One food's constraint evidence in words. `no_match` is never worded as suitable."""
    state, basis = row["state"], row["basis"]
    if state == "conflict":
        where = {"label": "on the label", "food_type": "by its kind", "food_name": "in its name"}.get(basis, "")
        return f" <span class='badge stop'>Conflict {_e(where)}: {_e(', '.join(row['terms']))}</span>"
    if state == "unknown":
        return " <span class='badge warn'>Label not seen</span>"
    return " <span class='badge'>Label checked, no listed word found</span>" if basis == "label" else ""


def _ingredient(item: dict[str, Any], where: dict[str, Any], revision: int) -> str:
    was = f" <small>instead of {_e(item['instead_of'])}</small>" if item["instead_of"] else ""
    line = f"<li><strong>{_e(amount(item['amount'], item['unit']))}</strong> {_e(item['food'])}{was}{_check(item['check'])}"
    if item["swaps"]:
        picker = f"<label>Swap {_e(item['food'])} for <select name='with_food'>{_options((f, f) for f in item['swaps'])}</select></label>"
        size = (
            f"<label>{_e(item['unit'])} a serving <input name='amount' inputmode='decimal' maxlength='10' size='5' value='{_e(item['per_serving'])}'></label>"
        )
        line += _form("swap", revision, picker + size + "<button type='submit'>Swap</button>", food=item["food"], **where)
    return line + "</li>"


def _meal(meal: dict[str, Any], day: int, plan: dict[str, Any], opened: str) -> str:
    where, revision, spot = {"day": day, "slot": meal["slot"]}, plan["revision"], f"{day}-{meal['slot']}"
    unknown = sum(item["check"]["state"] == "unknown" for item in meal["ingredients"])
    clash = any(item["check"]["state"] == "conflict" for item in meal["ingredients"])
    mark = " <span class='badge stop'>Conflict</span>" if clash else f" <span class='badge warn'>{unknown} unknown</span>" if unknown else ""
    choices = [(r["name"], r["name"]) for r in plan["recipes"] if r["slot"] == meal["slot"] and r["fits"]]
    servings = f"<label>Servings <input type='number' name='servings' min='1' max='20' required value='{meal['servings']}'></label><button type='submit'>Update</button>"
    other = f"<label>Another recipe <select name='recipe'>{_options(choices, meal['recipe'])}</select></label><button type='submit'>Use it</button>"
    ate = f"<button type='submit'>{'Not eaten after all' if meal['eaten'] else 'Mark as eaten'}</button>"
    return (
        f"<div class='meal{' ate' if meal['eaten'] else ''}'><h4>{_e(meal['slot'].capitalize())}</h4>"
        f"<details id='meal-{day}-{_e(meal['slot'])}'{' open' if opened == spot else ''}><summary>{_e(meal['recipe'])}{mark}</summary>"
        f"<p><small>{_e(WHY[meal['why']])}. {'Eaten.' if meal['eaten'] else ''}</small></p>"
        f"{_form('servings', revision, servings, **where)}"
        f"<ul>{''.join(_ingredient(item, where, revision) for item in meal['ingredients'])}</ul>"
        f"{_form('meal', revision, other, **where)}{_form('eaten', revision, ate, eaten=0 if meal['eaten'] else 1, **where)}</details></div>"
    )


def _activity(row: dict[str, Any], on: str, today: date, revision: int) -> str:
    recorded = row["recorded"]
    state = "Not recorded yet" if recorded is None else f"Done, {recorded['minutes']} min" if recorded["done"] else "Recorded as not done"
    line = f"<li><strong>{_e(row['name'])}</strong>, {row['minutes']} min planned. {state}."
    if date.fromisoformat(on) <= today:
        minutes = (
            f"<label>Minutes done <input type='number' name='minutes' min='1' max='600' value='{(recorded or {}).get('minutes') or row['minutes']}'></label>"
        )
        line += _form("record", revision, minutes + "<button type='submit'>Done</button>", activity_id=row["id"], on=on, done=1)
        line += _form("record", revision, "<button type='submit'>Not done</button>", activity_id=row["id"], on=on, done=0)
    return line + "</li>"


def _days(plan: dict[str, Any], today: date, opened: str) -> str:
    cards = []
    for day in plan["days"]:
        on = date.fromisoformat(day["date"])
        meals = "".join(_meal(meal, day["day"], plan, opened) for meal in day["meals"])
        missing = [slot for slot in SLOTS if slot not in {meal["slot"] for meal in day["meals"]}]
        gaps = f"<p><small>No recipe fits {_e(' or '.join(missing))} with your preferences. Add your own recipe below.</small></p>" if missing else ""
        acts = "".join(_activity(row, day["date"], today, plan["revision"]) for row in day["activities"])
        cards.append(
            f"<section class='week-day' aria-label='{WEEKDAYS[on.weekday()]}'><h3>{WEEKDAYS[on.weekday()]} <small>{_e(day['date'])}</small></h3>{meals}{gaps}"
            + (f"<div class='meal'><h4>Activity you approved</h4><ul class='acts'>{acts}</ul></div>" if acts else "")
            + "</section>"
        )
    return f"<div class='week-days' tabindex='0' role='region' aria-label='The week, day by day'>{''.join(cards)}</div>"


def shopping_rows(plan: dict[str, Any], action: str) -> str:
    """The meal plan's shopping lines with their check-offs. `action` is the posting page, so Home & Energy can show the same list."""
    rows = []
    for row in plan["shopping"]:
        unit = row["unit"]
        about = [f"planned {amount(row['planned'], unit)}"]
        if row["at_home"] != "0":
            about.append(f"{amount(row['at_home'], unit)} counted at home")
        if row["bought"] != "0" and row["remaining"] != "0":
            about.append(f"{amount(row['bought'], unit)} already bought")
        got = row["remaining"] == "0"
        enough = row["needed"] == "0"
        head = "Enough at home" if enough else f"Bought {amount(row['bought'], unit)}" if got else f"{amount(row['remaining'], unit)} to buy"
        fields = "".join(
            f"<input type='hidden' name='{k}' value='{_e(v)}'>" for k, v in (("revision", plan["revision"]), ("food", row["food"]), ("unit", unit))
        )
        button = (
            "" if enough else f"<input type='hidden' name='bought' value='{0 if got else 1}'><button type='submit'>{'Not bought' if got else 'Got it'}</button>"
        )
        rows.append(
            f"<li{' class=got' if got else ''}><span><b>{_e(row['food'])}</b>: {_e(head)}<br><small>{_e(', '.join(about))}. For {_e(', '.join(row['meals']))}.</small></span>"
            + (f"<form method='post' action='{action}'>{fields}{button}</form>" if button else "")
            + "</li>"
        )
    return f"<ul class='grocery'>{''.join(rows)}</ul>" if rows else "<p>No meals are planned, so there is nothing to buy for them.</p>"


def _rules(plan: dict[str, Any]) -> str:
    said = [
        f"<li>No {_e(GROUP_WORDS[r['group']].lower())}"
        + (f" <small>from your saved preference: “{_e(r['words'])}”</small>" if r["from"] == "saved_preference" else " <small>you ticked this</small>")
        + "</li>"
        for r in plan["constraints"]
    ]
    boxes = "".join(
        f"<label><input type='checkbox' name='group_{g}' value='1'{' checked' if g in plan['avoid'] else ''}> {words}</label> "
        for g, words in GROUP_WORDS.items()
    )
    return (
        "<section class='card'><h2>What your meals leave out</h2>"
        + (f"<ul>{''.join(said)}</ul>" if said else "<p>Nothing yet. Tick what you do not eat, or save a preference such as “I am vegetarian” in Memory.</p>")
        + _form("avoid", plan["revision"], boxes + "<button type='submit'>Save</button>")
        + "<p><small>Saved preferences are changed in <a href='/memory'>Memory</a>. Atlas looks for listed words only. It does not confirm that a food is suitable or safe for an allergy.</small></p></section>"
    )


def _prepare(plan: dict[str, Any], today: date) -> str:
    start = plan["week_start"] or (today + timedelta(days=-today.weekday() % 7)).isoformat()
    served = next((meal["servings"] for day in plan["days"] for meal in day["meals"]), 2)
    goals = "".join(f"<option value='{_e(goal['goal_id'])}|{goal['version']}'>{_e(goal['text'])}</option>" for goal in plan.get("goals", []))
    fields = (
        f"<label>Week starts <input type='date' name='week_start' required value='{_e(start)}'></label>"
        f"<label>Servings a meal <input type='number' name='servings' min='1' max='20' required value='{served}'></label>"
        f"<label>Optional saved goal <select name='goal_hint'><option value=''>No goal selected</option>{goals}</select></label>"
        "<label><input type='checkbox' name='use_model' value='1' checked> Use your local model to help choose recipes</label>"
        f"<button type='submit'>{'Prepare again' if plan['state'] == 'planned' else 'Prepare my week'}</button>"
    )
    current = plan.get("preparation")
    summary = ""
    if current:
        messages = {
            "local_model": "Local model favoured eligible recipes. Amounts and restrictions are checked by code.",
            "not_requested": "The recipe rules prepared this plan without the local model.",
            "model_unavailable": "Local model unavailable; the recipe rules prepared this plan.",
            "candidate_limit": "Recipe candidates exceed the local model review limit; recipe rules prepared this plan.",
            "invalid_choice": "The local model did not return valid recipe choices; recipe rules prepared this plan.",
        }
        selected = current.get("goal")
        goal_note = (
            f" Goal selected: {_e(selected['text'])}."
            if selected
            else (" The selected goal is no longer in the current goal list; review this plan again." if not current["goal_current"] else "")
        )
        chosen = f" Favoured recipes: {_e(', '.join(current['recipes']))}." if current["recipes"] else ""
        summary = f"<p><strong>{_e(messages.get(current['method'], 'Preparation method unavailable.'))}</strong>{goal_note}{chosen}</p>"
    note = (
        "Preparing again keeps the previous plan and eaten marks in history. Review dietary labels and substitutions before using the plan."
        if plan["state"] == "planned"
        else "Atlas uses eligible starter and owner recipes only. Your approved activity is not prescribed by the model. Nothing is ordered."
    )
    return f"<section class='card'><h2>Prepare a week</h2>{_form('propose', plan['revision'], fields)}{summary}<p><small>{note}</small></p></section>"


def _history(plan: dict[str, Any]) -> str:
    revisions = plan.get("archive", [])
    if not revisions:
        return ""
    rows = "".join(
        f"<li><strong>{_e(row['week_start'])}</strong> · Revision {row['archive_id']} · "
        f"{row['meals_eaten']} of {row['meals_planned']} meals marked eaten. "
        + _form("reopen", plan["revision"], "<button type='submit'>Open this revision</button>", archive_id=row["archive_id"])
        + "</li>"
        for row in reversed(revisions)
    )
    return (
        "<section class='card'><h2>Earlier meal plans</h2><p>Each previous plan is preserved, including same-week revisions. Opening one keeps your current plan in history.</p>"
        + f"<p class='note'>{len(revisions)} of {MAX_ARCHIVE} preserved revisions. At the limit, replacing a plan is refused rather than deleting history.</p>"
        + f"<ul>{rows}</ul></section>"
    )


def _progress(plan: dict[str, Any]) -> str:
    p = plan["progress"]
    share = 100 * p["done"] // p["planned"] if p["planned"] else 0
    weeks = "".join(f"<tr><td>{_e(w['week_of'])}</td><td>{w['done']}</td><td>{w['not_done']}</td><td>{w['minutes']}</td></tr>" for w in p["weeks"])
    history = (
        f"<table><thead><tr><th>Week of</th><th>Done</th><th>Not done</th><th>Minutes</th></tr></thead><tbody>{weeks}</tbody></table>"
        if weeks
        else "<p>No activity has been recorded yet.</p>"
    )
    return (
        "<section class='card'><h2>Progress</h2>"
        f"<p><strong>{p['done']} of {p['planned']} planned activities done this week</strong>, {p['done_minutes']} of {p['planned_minutes']} minutes. "
        f"{p['not_done']} recorded as not done, {p['unrecorded']} not recorded.</p><div class='meter' aria-hidden='true'><i style='width:{min(share, 100)}%'></i></div>"
        f"<p>{p['meals_eaten']} of {p['meals_planned']} meals marked as eaten.</p>"
        "<p>Kept and removed (UC-065 disclosure):</p><ul>"
        f"<li>Activity records dropped past the 1,000-record log: {p['log_dropped']}</li>"
        f"<li>Eaten meals replaced by a new plan: {p['eaten_replaced']}</li>"
        f"<li>Older weeks not shown in the history table: {p['weeks_hidden']}</li></ul>"
        f"{history}<p><small>Counts only what you recorded.</small></p></section>"
    )


def _routine(plan: dict[str, Any]) -> str:
    rows = "".join(
        f"<li><strong>{_e(a['name'])}</strong>, {WEEKDAYS[a['weekday']]}, {a['minutes']} min. "
        f"<small>Approved by {'you' if a['approved_by'] == 'owner' else 'your practitioner, as you recorded it'} on {_e(a['approved_on'])}.</small>"
        + _form("remove_activity", plan["revision"], "<button type='submit'>Remove</button>", activity_id=a["id"])
        + "</li>"
        for a in plan["routine"]
    )
    fields = (
        "<label>Activity <input name='name' maxlength='80' required></label>"
        f"<label>Day <select name='weekday'>{_options(enumerate(WEEKDAYS))}</select></label>"
        "<label>Minutes <input type='number' name='minutes' min='1' max='600' required></label>"
        "<label>Approved by <select name='approved_by'><option value='owner'>Me</option><option value='practitioner'>My practitioner</option></select></label>"
        "<label><input type='checkbox' name='approved' value='1' required> I approve this activity for my week</label><button type='submit'>Add</button>"
    )
    listed = f"<ul>{rows}</ul>" if rows else "<p>No approved activity yet.</p>"
    return (
        f"<section class='card'><h2>Your approved routine</h2>{listed}{_form('activity', plan['revision'], fields)}"
        "<p><small>Atlas only schedules what you approve. It does not suggest exercise, and it gives no medical advice.</small></p></section>"
    )


def _labels(plan: dict[str, Any]) -> str:
    unknown = plan["unknown_labels"]
    gap = (
        f"<p role='status'><strong>Labels not seen for {_e(', '.join(unknown))}.</strong> Atlas cannot say what these contain until you add the label.</p>"
        if unknown
        else ""
    )
    rows = "".join(
        f"<li><strong>{_e(r['food'])}</strong> <small>from {_e(r['source'])}, added {_e(r['added_on'])}</small>"
        + (f"<details><summary>Owner-entered label evidence</summary><p>{_e(r['text'])}</p></details>" if r.get("text") else "")
        + _form("unlabel", plan["revision"], "<button type='submit'>Remove</button>", food=r["food"])
        + "</li>"
        for r in plan["labels"]
    )
    fields = (
        "<label>Food <input name='food' list='week-foods' maxlength='60' required></label>"
        "<label>Where the label is from <input name='source' maxlength='200' required placeholder='Packet in the kitchen'></label>"
        "<label>Ingredients on the label <textarea name='text' maxlength='2000' required></textarea></label><button type='submit'>Save and check label</button>"
    )
    return (
        f"<section class='card' id='labels'><h2>Food labels</h2>{gap}{f'<ul>{rows}</ul>' if rows else ''}{_form('label', plan['revision'], fields)}</section>"
    )


def _home_food(plan: dict[str, Any]) -> str:
    unit = f"<label>Unit <select name='unit'>{_options((u, u) for u in UNITS)}</select></label>"
    rows = "".join(f"<li>{_e(r['food'])}: {_e(amount(r['amount'], r['unit']))} <small>counted {_e(r['counted_on'])}</small></li>" for r in plan["pantry"])
    pantry = (
        "<label>Food <input name='food' list='week-foods' maxlength='60' required></label><label>Amount <input name='amount' inputmode='decimal' maxlength='10' required></label>"
        + unit
        + "<button type='submit'>Save</button>"
    )
    recipe = (
        f"<label>Name <input name='name' maxlength='80' required></label><label>Meal <select name='slot'>{_options((s, s.capitalize()) for s in SLOTS)}</select></label>"
        "<label>Ingredients for one serving, one a line, such as: cooked chickpeas, 150 g <textarea name='ingredients' maxlength='2000' required></textarea></label>"
        "<button type='submit'>Save recipe</button>"
    )
    own = "".join(f"<li>{_e(r['name'])} <small>{_e(r['slot'])}</small></li>" for r in plan["recipes"] if r["origin"] == "own")
    return (
        f"<section class='card'><h2>Food at home</h2>{f'<ul>{rows}</ul>' if rows else '<p>Nothing counted, so nothing is assumed to be at home.</p>'}"
        f"{_form('pantry', plan['revision'], pantry)}<p><small>An amount of 0 removes it.</small></p></section>"
        f"<section class='card'><h2>Your recipes</h2>{f'<ul>{own}</ul>' if own else ''}{_form('recipe', plan['revision'], recipe)}</section>"
    )


def render(plan: dict[str, Any], today: date, notice: str = "", opened: str = "") -> str:
    """Render the week plan with its meals and the foods list."""
    said = f"<p role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    foods = sorted({i["food"] for d in plan["days"] for m in d["meals"] for i in m["ingredients"]})
    listing = "<datalist id='week-foods'>" + "".join(f"<option value='{_e(f)}'></option>" for f in foods) + "</datalist>"
    top = f"<div class='panels'>{_prepare(plan, today)}{_rules(plan)}</div>"
    side = f"{_routine(plan)}{_labels(plan)}{_home_food(plan)}{listing}"
    if plan["state"] == "none":
        return f"{said}{top}<div class='panels'>{side}</div>"
    clash = (
        f"<p role='alert'>These foods conflict with what you leave out: {_e(', '.join(plan['conflicts']))}. Swap them, or prepare the week again.</p>"
        if plan["conflicts"]
        else ""
    )
    left = sum(row["remaining"] != "0" for row in plan["shopping"])
    shop = f"<section class='card wide' id='shopping'><h2>Shopping for this week</h2><p>{left} still to buy. <a href='/household#shopping'>Open the household list</a></p>{shopping_rows(plan, ROUTE + '/bought')}</section>"
    return f"{said}{top}{clash}{_days(plan, today, opened)}<div class='panels'>{shop}{_progress(plan)}{_history(plan)}{side}</div>"


def _html(body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Meals and activity</title><style>{CSS}{PAGE_CSS}</style></head><body>{open_shell('health')}<h1>Meals and activity</h1>{body}{close_shell()}</body></html>"
    ).encode()


def page(link: Any, today: date, notice: str = "", opened: str = "") -> bytes:
    """Render the week planning page from the Core's plan, or a not connected notice."""
    if link is None:
        return _html(empty_state("The Core is not connected", "Start Atlas with the Core connection to plan a week.", "/home", "Back to home"))
    plan = link.household(WEEK_API, None).get("result")
    if plan is None:
        return _html("<p role='alert'>The Core did not return your plan, so nothing is shown.</p>")
    return _html(render(plan, today, notice, opened))


def _ingredients(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        found = _INGREDIENT.fullmatch(line)
        if found is None:
            raise ValueError(line)
        rows.append({"food": found[1], "amount": found[2], "unit": "piece" if found[3].startswith("piece") else found[3]})
    return rows


def body_of(op: str, form: dict[str, str]) -> dict[str, Any]:
    """The form as the Core's typed change. A value that is not what the field needs raises ValueError; the Core validates the rest."""
    body: dict[str, Any] = {"op": op}
    for name, raw in form.items():
        value = raw.strip()
        if name == "goal_hint":
            if value:
                identity, separator, version = value.rpartition("|")
                if not separator or not identity or not version.isdigit():
                    raise ValueError(name)
                body["goal_id"], body["goal_version"] = identity, int(version)
            continue
        if op == "avoid" and name.startswith("group_"):
            continue
        if name in WHOLE:
            if not re.fullmatch(r"[0-9]{1,9}", value):
                raise ValueError(name)
            body[name] = int(value)
        elif name in FLAGS:
            body[name] = value == "1"
        else:
            body[name] = " ".join(value.split()) if name != "ingredients" else value
    if op == "avoid":
        body["groups"] = [g for g in GROUP_WORDS if form.get(f"group_{g}") == "1"]
    if op == "recipe":
        body["ingredients"] = _ingredients(form.get("ingredients", ""))
    if op == "record" and not body.get("done"):
        body.pop("minutes", None)
    return body


def handle(path: str, form: dict[str, str], link: Any, today: date) -> tuple[bytes, str]:
    """One owner change. Returns the page, or b"" and where to go when it was saved (so a reload does not send it again)."""
    op = path.removeprefix(ROUTE + "/")
    if link is None:
        return page(None, today), ""
    try:
        reply = link.household(WEEK_API, body_of(op, form))
    except ValueError:
        reply = {"code": "invalid_request"}
    if "result" not in reply:
        return page(link, today, REFUSED.get(str(reply.get("code")), "Nothing was confirmed. Read the plan below before trying again.")), ""
    spot = f"{form['day']}-{form['slot']}" if {"day", "slot"} <= form.keys() else ""
    anchor = f"#meal-{spot}" if spot else "#shopping" if op == "bought" else ""
    return b"", f"{ROUTE}?done={op}" + (f"&open={quote(spot)}" if spot else "") + anchor
