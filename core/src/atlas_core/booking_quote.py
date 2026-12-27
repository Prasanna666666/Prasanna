"""A read-only, scoped booking offer. Exact reported terms, never inferred refunds or a reservation."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from .vocabulary import load as vocabulary_load

QUOTE = re.compile(r"[A-Za-z0-9._-]{1,80}")
# Only currency scales explicitly supported by the exact-price Mac review.
# This is a connector quote unit, not the legacy Finance store's hundredths.
QUOTE_CURRENCIES = vocabulary_load("booking_currencies", "frozenset")
REQUIRED = {
    "id",
    "provider",
    "itinerary",
    "currency",
    "total_minor",
    "travellers",
    "fees_included",
    "expires_at",
    "refund_policy",
    "refund_fee_minor",
    "refund_before",
}
MAX_OFFERS = 50
MAX_PARTY = 20
MIN_TIME_CHARS = 19
MAX_TIME_CHARS = 40
MAX_MINOR = 10**12


def _instant(value: Any) -> datetime:
    if not isinstance(value, str) or not MIN_TIME_CHARS <= len(value) <= MAX_TIME_CHARS:
        raise ValueError
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None or parsed.microsecond:
        raise ValueError
    return parsed.astimezone(UTC)


def _cost(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_MINOR


def _typed_offer(offer: dict[str, Any], now: datetime) -> dict[str, Any]:
    if set(offer) != REQUIRED or not isinstance(offer["provider"], str) or not QUOTE.fullmatch(offer["provider"]):
        raise ValueError
    itinerary = offer["itinerary"]
    if not isinstance(itinerary, str) or not itinerary.isprintable() or not itinerary.strip() or len(itinerary) > 180:  # noqa: PLR2004 - provider preview limit
        raise ValueError
    currency, payment, party = offer["currency"], offer["total_minor"], offer["travellers"]
    if not isinstance(currency, str) or currency not in QUOTE_CURRENCIES or not _cost(payment) or type(party) is not int or not 1 <= party <= MAX_PARTY:
        raise ValueError
    if offer["fees_included"] is not True:
        raise ValueError  # a partial price is not the final price
    expiry = _instant(offer["expires_at"])
    price = {
        "id": offer["id"],
        "provider": offer["provider"],
        "itinerary": itinerary,
        "currency": currency,
        "total_minor": payment,
        "travellers": party,
        "expires_at": expiry.isoformat(),
    }
    outlook = _refund(offer, now)
    return {"status": "reported_offer", "offer": {**price, **outlook}} if expiry > now else {"status": "expired"}


def _refund(offer: dict[str, Any], now: datetime) -> dict[str, Any]:
    policy, amount, raw = offer["refund_policy"], offer["refund_fee_minor"], offer["refund_before"]
    if policy in ("nonrefundable", "unknown") and amount is None and raw is None:
        return {"refund_policy": policy, "refund_fee_minor": None, "refund_before": None}
    if policy != "refundable" or not _cost(amount) or amount > offer["total_minor"]:
        raise ValueError
    deadline = _instant(raw)
    return {"refund_policy": "window_passed" if deadline <= now else "refundable", "refund_fee_minor": amount, "refund_before": deadline.isoformat()}


def quote_preview(report: Any, quote_id: str, now: datetime) -> dict[str, Any]:
    """Build the preview of a booking quote from the offers in a report, validated against the quote ID and time."""
    offers = report.get("offers") if isinstance(report, dict) else None
    if not isinstance(offers, list) or len(offers) > MAX_OFFERS:
        return {"status": "unavailable"}
    matches = [offer for offer in offers if isinstance(offer, dict) and offer.get("id") == quote_id]
    if not matches:
        return {"status": "no_match"}
    if len(matches) != 1:
        return {"status": "unavailable"}
    try:
        return _typed_offer(matches[0], now)
    except (ValueError, OverflowError):
        return {"status": "unavailable"}
