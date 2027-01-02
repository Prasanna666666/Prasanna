"""One reviewed travel booking followed by an optional private Atlas calendar/note workflow."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from .actions import CATEGORY, ActionGateway, preview_workflow_approval, run_workflow, workflow_approval_matches, workflow_first_outcome
from .errors import CoreError
from .records import Record, RecordError

_BOOK = "travel.book"
_CALENDAR = "calendar.create"
_NOTE = "notes.create"


def _moment(value: str) -> datetime:
    try:
        date = datetime.fromisoformat(value)
    except ValueError:
        raise CoreError("invalid_request") from None
    if date.utcoffset() is None:
        raise CoreError("invalid_request")
    return date


def _compose(draft: dict[str, Any], now: datetime) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    key = "travel-book-and-plan:" + draft["request_key"]
    item = draft["calendar"]
    title, start, end = item["title"].strip(), item["starts"], item["ends"]
    span = _moment(end) - _moment(start)
    if not title or span < timedelta(minutes=1) or span > timedelta(days=90) or _moment(start) <= now:
        raise CoreError("invalid_request")
    token = hashlib.sha256(key.encode()).hexdigest()[:24]
    calendar = {"id": "booked-trip-" + token, "title": title, "date": start, "fields": {"starts": start, "ends": end}}
    steps = [(_BOOK, draft["offer"]), (_CALENDAR, calendar)]
    local_notes = draft.get("note", "").strip()
    if local_notes:
        steps.append((_NOTE, {"id": "booked-trip-note-" + token, "title": title, "date": start, "fields": {"text": local_notes}}))
    try:
        for name, payload in steps[1:]:
            domain = name.split(".", 1)[0]
            Record(payload["id"], domain, payload["date"], payload["title"], payload["fields"])
    except RecordError:
        raise CoreError("invalid_request") from None
    return key, steps


def _token(scope: str, key: str, steps: list[tuple[str, dict[str, Any]]]) -> str:
    exact = json.dumps([key, steps], sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hmac.digest(scope.encode(), exact, "sha256").hex()


class BookingWorkflow:
    """Workflow that prepares and applies a booking through the action gateway."""

    def __init__(
        self,
        gateway: ActionGateway,
        binding: Callable[[], str | None],
        quote: Callable[[str], dict[str, Any]],
    ) -> None:
        self._gateway, self._binding, self._quote = gateway, binding, quote

    def _capable(self, steps: list[tuple[str, dict[str, Any]]]) -> bool:
        specs = {spec.name: spec for spec in self._gateway.specs()}
        travel = specs.get(_BOOK)
        local = {spec.name for spec in specs.values() if spec.connector is None and spec.effects == frozenset({"local_reversible"})}
        return travel is not None and travel.connector == "travel" and travel.category == CATEGORY["spend"] and all(name in local for name, _ in steps[1:])

    def prepare(self, request: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Compose a booking request into its steps and prepare them for approval under the owner check."""
        scope = self._binding()
        key, steps = _compose(request, self._gateway.clock())
        if not owner_active() or not scope or not self._capable(steps) or not self._gateway.reversible_policy()["allow_reversible_writes"]:
            return {"status": "unavailable"}
        offer = request["offer"]
        current = self._quote(offer["id"])
        if current.get("status") != "reported_offer" or current.get("offer") != offer or offer["refund_policy"] == "window_passed":
            return {"status": "changed"}
        preview = preview_workflow_approval(self._gateway, steps, key=key, precondition=lambda: owner_active() and self._binding() == scope)
        if preview.status != "needs_approval" or preview.approval_id is None or preview.approval_expires_at is None:
            return {"status": "changed"}
        return {"status": "ready", "review_stamp": _token(scope, key, steps), "approval_id": preview.approval_id, "expires_at": preview.approval_expires_at}

    def apply(self, request: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Compose a booking request into its steps and apply them through the gateway under the owner check."""
        scope = self._binding()
        key, steps = _compose(request, self._gateway.clock())
        if not owner_active() or not scope or not self._capable(steps) or not hmac.compare_digest(request["review_stamp"], _token(scope, key, steps)):
            return {"status": "changed"}
        approval = request["approval_id"]
        offer = request["offer"]
        previous = workflow_first_outcome(self._gateway, key, _BOOK, offer)
        refused = self._authorise_first_attempt(previous, scope, key, offer, approval, owner_active)
        if refused is not None:
            return refused
        if previous is not None and previous.code == "outcome_unknown":
            return {"status": "unconfirmed"}
        report = run_workflow(
            self._gateway,
            steps,
            key=key,
            approvals={0: approval},
            first_precondition=lambda: self._binding() == scope,
            owner_active=owner_active,
        )
        if not owner_active():
            return {"status": "unavailable"}
        return self._booking_outcome(report, key, offer)

    def _authorise_first_attempt(
        self,
        previous: Any,
        scope: Any,
        key: str,
        offer: Any,
        approval: str,
        owner_active: Callable[[], bool],
    ) -> dict[str, Any] | None:
        """Grant the owner's approval for a first attempt; None when the attempt may go ahead, else the refusal to return."""
        if previous is not None:
            return None
        if not self._gateway.reversible_policy()["allow_reversible_writes"]:
            return {"status": "unavailable"}
        if not workflow_approval_matches(self._gateway, key, _BOOK, offer, approval) or not self._gateway.grant(
            approval,
            by_owner=True,
            owner_active=lambda: owner_active() and self._binding() == scope,
        ):
            return {"status": "changed"}
        return None

    def _booking_outcome(self, report: Any, key: str, offer: Any) -> dict[str, Any]:
        """The result the owner sees after the workflow ran: booked and saved, booked locally only, or unconfirmed or changed."""
        final = workflow_first_outcome(self._gateway, key, _BOOK, offer)
        if report.detail == "quote_already_attempted" or _BOOK in report.uncertain or (final is not None and final.code == "outcome_unknown"):
            return {"status": "unconfirmed"}
        if final is None or final.status != "done":
            return {"status": "changed"}
        receipt = self._gateway.confirmed_workflow_result(final, _BOOK, offer)
        if receipt is None or not {"booking_reference", "paid_minor", "currency"} <= receipt.keys():
            return {"status": "unconfirmed"}
        booking = {k: receipt[k] for k in ("booking_reference", "paid_minor", "currency")}
        if report.status == "completed":
            return {"status": "booked_and_saved", "booking": booking}
        return {"status": "booked_local_not_confirmed", "booking": booking}
