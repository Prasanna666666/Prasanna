"""A web task in two parts: READ steps run on their own, then every ACT step is shown in one list and runs only after the
owner approves that list. Each act is a separate approval for its exact payload, works once, and stops the run if one fails.

Read steps: a public https address only (site_profiles.public_secure_site). Act steps: one of the named kinds below.
Page content is untrusted: a read returns text for the owner to look at; it cannot add or change an act step.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from .actions import ActionGateway, ActionSpec

ACTS = {
    "buy": "spend",
    "book": "external_send",
    "apply": "external_send",
    "submit": "external_send",
    "send": "external_send",
    "upload": "external_send",
    "cancel": "external_send",
    "delete": "local_irreversible",
}
MAX_STEPS = 50
MAX_PAYLOAD_CHARS = 4000
PREFIX = "web."


class TaskError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def split(steps: list[dict[str, Any]], is_public: Callable[[str], bool]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Check every step. Returns (reads, acts). Any unknown or unsafe step refuses the whole task before anything runs."""
    if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        raise TaskError("bad_steps")
    reads: list[dict[str, str]] = []
    acts: list[dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict):
            raise TaskError("bad_step")
        kind = step.get("kind")
        if kind == "read":
            url = step.get("url")
            if not isinstance(url, str) or not is_public(url):
                raise TaskError("read_not_allowed")
            reads.append({"url": url})
        elif kind == "act":
            action = step.get("action")
            payload = step.get("payload")
            if action not in ACTS or not isinstance(payload, dict):
                raise TaskError("bad_act")
            if len(json.dumps(payload, sort_keys=True, default=str)) > MAX_PAYLOAD_CHARS:
                raise TaskError("payload_too_large")
            acts.append({"action": action, "payload": payload})
        else:
            raise TaskError("bad_step")
    return reads, acts


def register(gateway: ActionGateway, executor: Callable[[str, dict[str, Any]], dict[str, Any]]) -> None:
    """Register each act kind with the approval gateway. The executor performs the act on the site (or raises)."""
    for action, effect in ACTS.items():

        def handler(payload: dict[str, Any], _action: str = action) -> dict[str, Any]:
            return executor(_action, payload)

        gateway.register(ActionSpec(PREFIX + action, frozenset({effect}), handler))


def prepare(gateway: ActionGateway, acts: Iterable[dict[str, Any]], task_key: str) -> dict[str, Any]:
    """Ask for every act. Nothing runs. Returns the one list to show the owner, with each act's exact payload."""
    items = []
    for index, act in enumerate(acts):
        key = f"{task_key}-{index}"
        outcome = gateway.propose(PREFIX + act["action"], act["payload"], origin="owner_request", idempotency_key=key)
        if outcome.status != "needs_approval":
            raise TaskError(outcome.status)
        items.append({"action": act["action"], "payload": act["payload"], "approval_id": outcome.approval_id, "key": key})
    return {"task_key": task_key, "items": items}


def approve(gateway: ActionGateway, bundle: dict[str, Any]) -> dict[str, Any]:
    """The owner approved the whole list. Runs each act in order, once each. Stops at the first act that does not finish."""
    done: list[str] = []
    for item in bundle["items"]:
        if not gateway.grant(item["approval_id"], by_owner=True):
            return {"done": done, "stopped_at": item["action"], "code": "approval_refused"}
        outcome = gateway.propose(
            PREFIX + item["action"], item["payload"], origin="owner_request", idempotency_key=item["key"], approval_id=item["approval_id"]
        )
        if outcome.status != "done":
            return {"done": done, "stopped_at": item["action"], "code": outcome.status}
        done.append(item["action"])
    return {"done": done, "stopped_at": None, "code": "all_done"}
