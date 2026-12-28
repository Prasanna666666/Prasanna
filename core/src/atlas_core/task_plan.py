"""UC-061 / UC-062: the Core's one planning call for a browser or desktop task (POST /v1/task-plan).

The installed local model is given the owner's words and choices only, and its reply is returned only when it passes the same checks the
task itself applies, narrowed to what the owner listed: no page, form, fact name or app the owner did not give. Nothing is read, opened,
saved or run here."""

from __future__ import annotations

import json
import re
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


_FORMATS = {
    "date": re.compile(r"\d{4}-\d{2}-\d{2}"),
    "time": re.compile(r"\d{2}:\d{2}"),
    "datetime": re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}"),
    "number": re.compile(r"-?\d+(?:\.\d+)?"),
}
_UNSAFE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MAX_VALUE = 16_384


def _field_value(field: dict[str, Any], value: Any) -> str | None:
    """The value as the page's own field takes it, or None when it does not fit: a choice is one of the listed ones, a date is a date."""
    text = str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""
    if not text or len(text) > MAX_VALUE or _UNSAFE.search(text.replace("\r\n", "\n")):
        return None
    if field["kind"] == "choice":
        return next((option for option in field.get("options", []) if option.casefold() == text.casefold()), None)
    if field["kind"] == "datetime":
        text = text.replace(" ", "T")[:16]
    shape = _FORMATS.get(field["kind"])
    return text if shape is None or shape.fullmatch(text) else None


def _page(body: dict[str, Any], text: str) -> dict[str, Any]:
    """CMP-01: the one form of the page the owner's sentence is about, with the values it gives. It is a proposal: the page shows it and saves nothing itself."""
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        return _empty("not_planned")
    values = raw.get("values") if isinstance(raw, dict) else None
    form = next((form for form in body["forms"] if isinstance(raw, dict) and form["name"] == raw.get("form")), None)
    if form is None or not isinstance(values, dict):
        return _empty("not_planned")
    fields = {field["name"]: field for field in form["fields"]}
    found = [{"name": name, "value": value} for name, given in values.items() if name in fields and (value := _field_value(fields[name], given)) is not None]
    return {**_empty("planned"), "fill": {"form": form["name"], "values": found}} if found else _empty("not_planned")


def plan_owner_task(model: ModelGateway, body: dict[str, Any], choice: str | None = None) -> dict[str, Any]:
    """`body` is a validated OwnerTaskPlanRequest; the reply is an OwnerTaskPlan."""
    kind = body["kind"]
    request = json.dumps({key: value for key, value in body.items() if key != "kind"}, ensure_ascii=False)
    try:
        with task_mode(None, choice=choice):
            text = plan_for_task(model, f"{kind}_task", request)
    except (ModelUnavailable, RuntimeFailure):
        return _empty("model_unavailable")
    if kind == "page":
        return _page(body, _json_part(text))
    return _browser(body, _json_part(text)) if kind == "browser" else _desktop(_json_part(text))
