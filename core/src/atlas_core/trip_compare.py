"""Exact math for owner-supplied trip quotes. Never contacts a provider or writes a record."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from .contracts import validate
from .errors import CoreError

LIMIT = 16_384
COSTS = ("route_minor", "stay_minor", "other_minor")


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _parse_request(raw: bytes) -> dict[str, Any]:
    """Size-check, parse and schema-validate the raw request."""
    if len(raw) > LIMIT:
        raise CoreError("invalid_request")
    try:
        body = json.loads(raw, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise CoreError("invalid_request") from None
    validate("TripCompareRequest", body, "1.1")
    return body


def _check_request_types(body: dict[str, Any]) -> None:
    if body["budget_minor"] is not None and type(body["budget_minor"]) is not int:
        raise CoreError("invalid_request")
    if any(option[key] is not None and type(option[key]) is not int for option in body["options"] for key in COSTS):
        raise CoreError("invalid_request")
    if len({option["id"] for option in body["options"]}) != len(body["options"]):
        raise CoreError("invalid_request")


def _cancellation_comparison(rows: list[dict[str, Any]], cancel_on: str | None) -> dict[str, Any]:
    if cancel_on is None:
        return {}
    losses = [row.get("nonrefundable_minor") for row in rows]
    least = _minimum_complete(losses)
    return {
        "cancel_on": cancel_on,
        "lowest_cancellation_loss_ids": [row["id"] for row in rows if least is not None and row.get("nonrefundable_minor") == least],
    }


def compare_trips(raw: bytes) -> dict[str, Any]:
    """Compare the trips in a raw document, refusing input over the size limit."""
    body = _parse_request(raw)
    _check_request_types(body)
    cancel_on = _cancellation_date(body)
    rows = [_row(option, body["budget_minor"], cancel_on=cancel_on) for option in body["options"]]
    totals = [row["total_minor"] for row in rows]
    lowest = _minimum_complete(totals)
    comparison = _cancellation_comparison(rows, cancel_on)
    return {
        **comparison,
        "currency": body["currency"],
        "budget_minor": body["budget_minor"],
        "status": "supplied_quotes_only",
        "options": rows,
        "lowest_cost_ids": [row["id"] for row in rows if lowest is not None and row["total_minor"] == lowest],
    }


def _minimum_complete(values: list[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    return min(known) if known and len(known) == len(values) else None


def _cancellation_date(body: dict[str, Any]) -> str | None:
    raw = body.get("cancel_on")
    if raw is None:
        if any("nonrefundable_minor" in option for option in body["options"]):
            raise CoreError("invalid_request")
        return None
    try:
        if date.fromisoformat(raw).isoformat() != raw:
            raise ValueError
    except (ValueError, TypeError):
        raise CoreError("invalid_request") from None
    return raw


def _row(option: dict[str, Any], budget: int | None, *, cancel_on: str | None) -> dict[str, Any]:
    missing = [key for key in COSTS if option[key] is None]
    total = None if missing else sum(option[key] for key in COSTS)
    cancellation = {}
    if cancel_on is not None:
        loss = option.get("nonrefundable_minor")
        if loss is not None and (type(loss) is not int or total is None or loss > total):
            raise CoreError("invalid_request")
        cancellation = {"nonrefundable_minor": loss, "refund_minor": None if loss is None or total is None else total - loss}
    return {
        **option,
        **cancellation,
        "missing": missing,
        "total_minor": total,
        "remaining_budget_minor": None if budget is None or total is None else budget - total,
    }
