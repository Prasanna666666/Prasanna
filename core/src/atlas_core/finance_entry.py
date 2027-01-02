"""Write recorded transactions and explicit bill plans locally. Does not move money or call a provider."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from .errors import CoreError
from .finance_calc import MONEY_DOMAIN, recorded_money
from .records import Record
from .recordstore import StoredRecords, StoreError


def owner_finance_entry(
    store: StoredRecords,
    body: dict[str, Any],
    *,
    today: date,
    commit_if_permitted: Callable[[Callable[[], None]], bool],
) -> dict[str, str]:
    """Save an owner finance entry from the request body and return the saved record."""
    identity = body["id"]
    try:
        if "original_id" in body:  # UC-L23: the owner's duplicate confirmation, or (null) taking it back
            status = store.mark_finance_duplicate(identity, body["original_id"], commit_if_permitted)
        elif "amount" in body:
            row = _record(body, today)
            added = store.add_owner_finance(row, commit_if_permitted)
            status = "saved" if added else "already_saved"
        else:
            status = store.remove_owner_finance(identity, commit_if_permitted)
    except StoreError as error:
        raise CoreError(error.code if error.code in ("source_denied", "not_found") else "conflict") from None
    return {"id": identity, "status": status}


def _record(body: dict[str, Any], today: date) -> Record:
    try:
        day = date.fromisoformat(body["date"])
        amount = Decimal(body["amount"])
        merchant, category = " ".join(body["description"].split()), " ".join(body["category"].split())
        if (body["kind"] != "planned_bill" and day > today) or day.isoformat() != body["date"] or amount <= 0 or not merchant or not category:
            raise ValueError
        recorded_money(amount)  # independently refuse an unrepresentable transaction before staging anything
        fields = {"amount": body["amount"], "currency": body["currency"], "kind": body["kind"], "category": category, "merchant": merchant}
        return Record(body["id"], MONEY_DOMAIN, day.isoformat(), merchant, fields)
    except (KeyError, TypeError, ValueError, ArithmeticError):  # decimal.InvalidOperation ("abc", "NaN") is an ArithmeticError, not a ValueError
        raise CoreError("invalid_request") from None
