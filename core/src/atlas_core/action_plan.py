"""UC-030: a planned multi-step task. The plan is checked against the registered actions, shown with each step's effects, and run only through the
Action Gateway as the owner's own request (`run_workflow`), which stops at any step that needs approval and rolls back completed effects on failure.

A plan names registered actions and their payloads only. It cannot register, widen or approve anything; the preview's `plan_id` is a digest of the exact
steps, so a run with any changed step is refused rather than run.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

from .errors import CoreError

MAX_STEPS = 8
MAX_PAYLOAD = 4_000  # serialised bytes per step
PLAN_ID = "plan-"


def check_plan(raw: Any, actions: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The steps as (action, payload) pairs. Refuses anything that is not a bounded list of registered actions with object payloads."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        raise CoreError("invalid_request")
    steps: list[tuple[str, dict[str, Any]]] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"action", "payload"} or not isinstance(item["action"], str):
            raise CoreError("invalid_request")
        name, payload = item["action"], item["payload"]
        if name not in actions or not isinstance(payload, dict):
            raise CoreError("invalid_request")
        if len(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()) > MAX_PAYLOAD:
            raise CoreError("invalid_request")
        steps.append((name, payload))
    return steps


def plan_id(steps: list[tuple[str, dict[str, Any]]]) -> str:
    """A digest of the exact steps: the owner's preview and the run must name the same plan."""
    canonical = json.dumps([[name, payload] for name, payload in steps], sort_keys=True, ensure_ascii=False)
    return sha256(canonical.encode()).hexdigest()


def preview(steps: list[tuple[str, dict[str, Any]]], actions: Mapping[str, Any]) -> dict[str, Any]:
    """Each step with the effects the gateway would apply. Nothing is run."""
    rows = []
    for index, (name, _payload) in enumerate(steps):
        spec = actions[name]
        rows.append({"index": index, "action": name, "effects": sorted(spec.effects), "connector": spec.connector})
    return {"plan_id": PLAN_ID + plan_id(steps), "count": len(steps), "steps": rows}
