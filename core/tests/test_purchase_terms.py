"""UC-L29: before approval, a purchase shows the vendor, item, price, terms, delivery date and cancellation conditions. Synthetic quotes."""

from __future__ import annotations

from datetime import UTC, datetime

from atlas_core.purchase_quote import purchase_preview

NOW = datetime(2026, 12, 17, 13, tzinfo=UTC)
QUOTE = {
    "id": "order-one",
    "vendor": "Fixture shop",
    "item": "Reusable bag",
    "quantity": 2,
    "destination": "Fixture delivery point",
    "currency": "EUR",
    "total_minor": 2350,
    "fees_included": True,
    "deliver_by": "2026-12-20",
    "expires_at": "2026-12-17T14:00:00+00:00",
    "cancellation": "cancellable",
    "cancel_before": "2026-12-17T13:30:00+00:00",
    "cancel_fee_minor": 0,
    "return_terms": "Unused items returnable in 14 days.",
}


def test_the_preview_shows_every_term_the_owner_must_see_before_approval():
    shown = purchase_preview({"offers": [dict(QUOTE)]}, "order-one", NOW)
    assert shown["status"] == "reported_offer"
    offer = shown["offer"]
    assert offer["vendor"] == "Fixture shop" and offer["item"] == "Reusable bag" and offer["quantity"] == 2  # vendor and item
    assert offer["total_minor"] == 2350 and offer["currency"] == "EUR" and offer["fees_included"] is True  # price, all fees in it
    assert offer["return_terms"] == "Unused items returnable in 14 days."  # terms
    assert offer["deliver_by"] == "2026-12-20" and offer["destination"] == "Fixture delivery point"  # date and where it goes
    assert offer["cancellation"] == "cancellable" and offer["cancel_before"] == "2026-12-17T13:30:00+00:00" and offer["cancel_fee_minor"] == 0  # cancellation


def test_a_quote_without_its_cancellation_conditions_is_not_offered_for_approval():
    unclear = {k: v for k, v in QUOTE.items() if k not in ("cancellation", "cancel_before", "cancel_fee_minor")}
    shown = purchase_preview({"offers": [unclear]}, "order-one", NOW)
    assert shown == {"status": "unavailable"}  # nothing to approve when the terms are not all known
