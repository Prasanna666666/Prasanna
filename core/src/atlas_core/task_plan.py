"""UC-061 / UC-062: the Core's one planning call for a browser or desktop task (POST /v1/task-plan).

The installed local model is given the owner's words and choices only, and its reply is returned only when it passes the same checks the
task itself applies, narrowed to what the owner listed: no page, form, fact name or app the owner did not give. Nothing is read, opened,
saved or run here."""

from __future__ import annotations

import json
from typing import Any

from .browser_task import check_plan
from .desktop_task import check_steps
from .gate import ModelGateway, ModelUnavailable, plan_for_task, task_mode
from .intelligence import RuntimeFailure


def _empty(state: str) -> dict[str, Any]:
    return {"state": state, "sources": [], "terms": [], "constraints": [], "form": None, "steps": []}


def _json_part(text: str) -> str:
    """The outermost braces of the reply: a small model often adds a sentence around its JSON."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else ""


def _browser(body: dict[str, Any], text: str) -> dict[str, Any]:
    given = body.get("form")
    pages = frozenset(body["pages"])
    plan = check_plan(text, body["task"], pages | ({given["url"]} if given else frozenset()))
    if plan is None or not set(plan["sources"]) <= pages:
        return _empty("not_planned")
    form = plan["form"]
    if form is not None:
        if given is None or form["url"] != given["url"] or not set(form["fields"].values()) <= set(body["fact_names"]):
            return _empty("not_planned")
        form = {**form, "fields": [{"selector": k, "fact": v} for k, v in form["fields"].items()]}
    return {**_empty("planned"), "sources": plan["sources"], "terms": plan["terms"], "constraints": plan["constraints"], "form": form}


def _without_blanks(text: str) -> str:
    """The plan without the empty fields a model fills in for the other kind of step ({"action": "type", "text": "milk", "button": ""}). Nothing else is changed."""
    try:
        plan = json.loads(text)
        plan["steps"] = [{key: value for key, value in step.items() if value not in ("", None)} for step in plan["steps"]]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return text  # check_steps says what is wrong with it
    return json.dumps(plan)


def _desktop(text: str) -> dict[str, Any]:
    steps = check_steps(_without_blanks(text))
    if steps is None:
        return _empty("not_planned")
    rows = [{"action": s["action"].removeprefix("desktop."), "value": s.get("text", s.get("button"))} for s in steps]
    return {**_empty("planned"), "steps": rows}


def plan_owner_task(model: ModelGateway, body: dict[str, Any], choice: str | None = None) -> dict[str, Any]:
    """`body` is a validated OwnerTaskPlanRequest; the reply is an OwnerTaskPlan."""
    kind = body["kind"]
    request = json.dumps({key: value for key, value in body.items() if key != "kind"}, ensure_ascii=False)
    try:
        with task_mode(None, choice=choice):
            text = plan_for_task(model, f"{kind}_task", request)
    except (ModelUnavailable, RuntimeFailure):
        return _empty("model_unavailable")
    return _browser(body, _json_part(text)) if kind == "browser" else _desktop(_json_part(text))
