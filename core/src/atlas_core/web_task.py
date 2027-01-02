"""A web task in two parts: READ steps run on their own, then every ACT step is shown in one list and runs only after the
owner approves that list. Each act is a separate approval for its exact payload, works once, and stops the run if one fails.

Read steps: a public https address only (site_profiles.public_secure_site). Act steps: one of the named kinds below.
Page content is untrusted: a read returns text for the owner to look at; it cannot add or change an act step.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlsplit

from .actions import ActionGateway, ActionNotPerformed, ActionSpec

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
    """Error raised for a web task problem, carrying a short code."""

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


def browser_executor(
    browser: Any, allowed_hosts: frozenset[str], schemes: frozenset[str] = frozenset({"https"})
) -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    """The real executor for web acts (CON-06): an approved act opens its own page, types its approved fields and presses its
    approved control, then reports the page it reached. An act whose page is off the allowed hosts, or whose control is missing, raises
    and the run stops there. Acts run only after the owner's approval of the exact payload (the gateway checks that)."""

    def run(action: str, payload: dict[str, Any]) -> dict[str, Any]:
        url, selector, fields = payload.get("url"), payload.get("selector"), payload.get("fields", {})
        if not isinstance(url, str) or not isinstance(selector, str) or not selector or not isinstance(fields, dict):
            raise ActionNotPerformed("bad_act_payload")
        host = urlsplit(url).hostname or ""
        if host not in allowed_hosts or urlsplit(url).scheme not in schemes:
            raise ActionNotPerformed("destination_not_allowed")
        final, _text = browser.open(url)
        if (urlsplit(final).hostname or "") != host:
            raise ActionNotPerformed("redirected_off_allow_list")
        for name, value in fields.items():
            if not isinstance(name, str) or not isinstance(value, str):
                raise ActionNotPerformed("bad_field")
            browser.fill(name, value)
        # The form as the page shows it after the fields are typed: the engine holds the click to this endpoint and these values (CON-04).
        form_action, _method, _text, entries = browser.form(selector)
        final, text = browser.press(selector, expect={"action": form_action, "body": entries})
        return {"done": True, "action": action, "host": urlsplit(final).hostname or "", "text": text[:200]}

    return run
