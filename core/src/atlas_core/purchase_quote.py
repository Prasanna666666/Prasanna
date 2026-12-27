"""Read one exact offer for an owned shopping connection; no checkout until explicitly approved."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .booking_quote import MAX_OFFERS, QUOTE, QUOTE_CURRENCIES, _cost, _instant

FIELDS = {
    "id",
    "vendor",
    "item",
    "quantity",
    "currency",
    "total_minor",
    "fees_included",
    "deliver_by",
    "expires_at",
    "cancellation",
    "cancel_before",
    "cancel_fee_minor",
    "return_terms",
    "destination",
}
MAX_QUANTITY = 100
MAX_ITEM = 180
MAX_TERMS = 300


def _plain(value: Any, size: int) -> str:
    if not isinstance(value, str) or not value.isprintable() or not value.strip() or len(value) > size:
        raise ValueError("invalid offer text")
    return value


def _offer_terms(raw: dict[str, Any], now: datetime) -> tuple[str, str, str, datetime]:
    """The plain fields, delivery estimate and expiry of an offer: vendor, item, return terms and the expiry instant."""
    if set(raw) != FIELDS or raw["fees_included"] is not True:
        raise ValueError("incomplete offer")
    if not isinstance(raw["currency"], str) or raw["currency"] not in QUOTE_CURRENCIES or not _cost(raw["total_minor"]):
        raise ValueError("incomplete price")
    units = raw["quantity"]
    if type(units) is not int or not 1 <= units <= MAX_QUANTITY:
        raise ValueError("invalid quantity")
    vendor, item = _plain(raw["vendor"], MAX_ITEM), _plain(raw["item"], MAX_ITEM)
    returns = _plain(raw["return_terms"], MAX_TERMS)
    _plain(raw["destination"], MAX_ITEM)
    delivery = date.fromisoformat(raw["deliver_by"])
    if delivery.isoformat() != raw["deliver_by"] or delivery < now.date():
        raise ValueError("invalid delivery estimate")
    return vendor, item, returns, _instant(raw["expires_at"])


def _cancel_before(raw: dict[str, Any], now: datetime) -> tuple[str | None, bool]:
    """The cancellation instant (None when not cancellable), and whether it has already passed."""
    policy, raw_cancel, fee = raw["cancellation"], raw["cancel_before"], raw["cancel_fee_minor"]
    if policy == "not_cancellable" and raw_cancel is None and fee is None:
        return None, False
    if policy == "cancellable" and _cost(fee) and fee <= raw["total_minor"]:
        stop = _instant(raw_cancel)
        if stop <= now:
            return None, True  # warn rather than switching to non-cancellable after preview
        return stop.isoformat(), False
    raise ValueError("unknown cancellation terms")


def _offer(raw: dict[str, Any], now: datetime) -> dict[str, Any]:
    vendor, item, returns, expiry = _offer_terms(raw, now)
    cancel, lapsed = _cancel_before(raw, now)
    if lapsed:
        return {"status": "expired"}
    if expiry <= now:
        return {"status": "expired"}
    return {
        "status": "reported_offer",
        "offer": raw | {"vendor": vendor, "item": item, "return_terms": returns, "expires_at": expiry.isoformat(), "cancel_before": cancel},
    }


def purchase_preview(report: Any, quote_id: str, now: datetime) -> dict[str, Any]:
    """Build the purchase preview for a quote from the report's offers, as of the given time."""
    offers = report.get("offers") if isinstance(report, dict) else None
    if not QUOTE.fullmatch(quote_id) or not isinstance(offers, list) or len(offers) > MAX_OFFERS:
        return {"status": "unavailable"}
    matches = [row for row in offers if isinstance(row, dict) and row.get("id") == quote_id]
    if not matches:
        return {"status": "no_match"}
    if len(matches) != 1:
        return {"status": "unavailable"}
    try:
        return _offer(matches[0], now)
    except (ValueError, TypeError, OverflowError):
        return {"status": "unavailable"}
