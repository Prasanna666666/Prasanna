"""The Travel screen of the local website (SCR-01): compare the owner's own trip options against a budget, and preview one quoted booking.

The booking preview (TRV-02) sends a quote ID to the Core's `/v1/travel/booking-preview` and shows the connected provider's exact offer.
It is read only: this page has no way to book or pay.

The owner types each option's amounts (in minor units, e.g. cents). The website sends them to the Core's `/v1/travel/compare`
(signed, enrolled owner client), which computes totals and remaining budget by code and reports the lowest-cost options.
No live fares, no provider lookups: the figures are only what the owner supplied. Everything shown is escaped.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from html import escape
from typing import Any

from atlas_shell import PLUG, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]

OPTIONS = 3  # the form offers three option rows; two or more are needed to compare
MAX_MINOR = 999_999_999  # the Core's limit for an amount in minor units
MIN_OPTIONS = 2
DIGITS = re.compile(r"[0-9]+")
CURRENCY_LENGTH = 3
FIELDS = ("route_minor", "stay_minor", "other_minor")
CHECKS = ("not_checked", "reviewed", "concern")  # the Core's entry, diet and access values (TripCompareRequest in the 1.1 contract)
BOOKING_PATH = "/travel/booking-preview"
TRIPS_PATH, CALENDAR_PATH = "/v1/records/travel", "/v1/records/calendar"
# ISO 4217 currencies whose minor unit is 1/100. For any other code only the whole minor units are shown: the decimal place is not assumed.
TWO_DECIMALS = frozenset({"AUD", "CAD", "CHF", "CNY", "DKK", "EUR", "GBP", "HKD", "INR", "NOK", "NZD", "SEK", "SGD", "USD"})
MAX_DAYS = 31
CHECKLIST = (("route_checked", "Route"), ("stay_checked", "Stay"), ("documents_checked", "Documents"), ("budget_checked", "Budget"))
CORE_BOOKING_PATH = "/v1/travel/booking-preview"
QUOTE_ID = re.compile(r"[A-Za-z0-9._-]{1,80}")
_BOOKING_STATES = {
    "not_connected": "No travel provider is connected, so there is no quote to show.",
    "no_match": "The provider has no offer with that quote ID.",
    "expired": "That quote has expired. Ask the provider for a new one.",
    "unavailable": "The quote cannot be shown: it is incomplete, excludes fees, or the provider could not answer.",
}
_REFUNDS = {
    "refundable": "Refundable",
    "window_passed": "The refund window has passed",
    "nonrefundable": "Not refundable",
    "unknown": "Refund terms are unknown",
}
NOT_CONNECTED = empty_state("Travel comparison is not available", "The comparison runs on this computer; it could not start.", "/home", "Back to home", PLUG)


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _minor(raw: str) -> int | None:
    raw = raw.strip()
    if raw == "":
        return None
    if not DIGITS.fullmatch(raw):  # ASCII digits only: str.isdigit() accepts characters such as superscripts that int() refuses
        return -1
    return int(raw) if int(raw) <= MAX_MINOR else -1


def _check(raw: str) -> str | None:
    """A form value must be one of the Core's check values; a blank one means not checked (review finding 2)."""
    value = raw.strip() or "not_checked"
    return value if value in CHECKS else None


def request_from_form(form: dict[str, str]) -> dict[str, Any] | None:
    """The Core's TripCompareRequest, or None when the form is not a valid comparison (fewer than two options, or a bad amount)."""
    currency = form.get("currency", "").strip().upper()
    budget = _minor(form.get("budget_minor", ""))
    options = []
    for index in range(1, OPTIONS + 1):
        option_id = form.get(f"id{index}", "").strip()
        if not option_id:
            continue
        values = {field: _minor(form.get(f"{field}{index}", "")) for field in FIELDS}
        checks = {
            "entry": _check(form.get(f"entry{index}", "")),
            "diet": _check(form.get(f"diet{index}", "")),
            "access": _check(form.get(f"access{index}", "")),
        }
        if any(v == -1 for v in values.values()) or any(value is None for value in checks.values()):
            return None
        options.append(
            {
                "id": option_id,
                **values,
                **checks,
            }
        )
    if len(currency) != CURRENCY_LENGTH or not currency.isalpha() or budget == -1 or len(options) < MIN_OPTIONS:
        return None
    if len({option["id"] for option in options}) != len(options):  # the Core refuses a repeated option id; the form is shown again instead
        return None
    return {"currency": currency, "budget_minor": budget, "options": options}


def _form(values: dict[str, str]) -> str:
    rows = []
    for index in range(1, OPTIONS + 1):
        cells = "".join(
            f"<label>{_text(name)} <input name='{name}{index}' value='{_text(values.get(name + str(index), ''))}' maxlength='32'></label> "
            for name in ("id", "route_minor", "stay_minor", "other_minor")
        ) + "".join(
            f"<label>{label} <select name='{name}{index}'>"
            + "".join(
                f"<option value='{choice}'{' selected' if values.get(name + str(index), 'not_checked') == choice else ''}>{choice.replace('_', ' ')}</option>"
                for choice in CHECKS
            )
            + "</select></label> "
            for name, label in (("entry", "Entry"), ("diet", "Diet"), ("access", "Access"))
        )
        rows.append(f"<fieldset><legend>Option {index}</legend>{cells}</fieldset>")
    return (
        "<form method='post' action='/travel/compare'>"
        f"<label>Currency <input name='currency' value='{_text(values.get('currency', 'EUR'))}' maxlength='3'></label> "
        f"<label>Budget (minor units) <input name='budget_minor' value='{_text(values.get('budget_minor', ''))}'></label>"
        + "".join(rows)
        + "<button type='submit'>Compare</button></form>"
    )


def _amount(minor: object, currency: object) -> str:
    """An exact decimal reading of whole minor units (no float), or the minor units alone when the currency's decimal place is not known."""
    if type(minor) is int and str(currency) in TWO_DECIMALS:
        return f"{Decimal(minor).scaleb(-2):.2f} {currency}"
    return "unknown" if minor is None else f"{minor} minor units"


def _day(stamp: object) -> date | None:
    """The calendar date written in the record, in the record's own offset."""
    try:
        return date.fromisoformat(str(stamp)[:10])
    except ValueError:
        return None


def _checklist(fields: dict[str, Any]) -> str:
    done = sum(fields.get(name) == "yes" for name, _ in CHECKLIST)
    words = {"yes": "checked", "no": "not checked"}
    items = "".join(
        f"<li>{'&#10003;' if fields.get(name) == 'yes' else '&#9675;'} {label}: {words.get(str(fields.get(name)), 'not recorded')}</li>"
        for name, label in CHECKLIST
    )
    packing = []
    for line in str(fields.get("packing_checklist") or "").split("\n"):
        parts = line.split("\t")
        if len(parts) > 1:
            where = f" ({parts[1]})" if len(parts) > 2 else ""  # noqa: PLR2004 - marker, section, name
            packing.append(f"<li>{'&#10003; packed' if parts[0] == '1' else '&#9675; to pack'}: {_text(parts[-1] + where)}</li>")
    packed = sum("&#10003;" in item for item in packing)
    listing = f"<p>Packing: {packed} of {len(packing)} packed.</p><ul>{''.join(packing)}</ul>" if packing else "<p>No packing list is recorded.</p>"
    return (
        f"<h3>Booking and budget checklist</h3><p><progress max='{len(CHECKLIST)}' value='{done}'></progress> {done} of {len(CHECKLIST)} checks done</p>"
        f"<p>Booking: {_text(fields.get('booking') or 'none recorded')}</p><ul>{items}</ul>{listing}"
        "<p><small>A trip record holds no amounts. Exact totals come from the option comparison and the booking preview below.</small></p>"
    )


def _timeline(fields: dict[str, Any], events: list[dict[str, Any]] | None) -> str:
    first = _day(fields.get("starts"))
    if first is None:
        return "<h3>Itinerary</h3><p>This trip has no readable start date.</p>"
    last = max(_day(fields.get("ends")) or first, first)
    total = (last - first).days + 1
    days = []
    for number in range(min(total, MAX_DAYS)):
        day = first + timedelta(days=number)
        entries = []
        if day == first:
            entries.append(f"Trip starts: {_text(fields.get('starts'))}")
        for event in events or []:
            data = event.get("fields") or {}
            if _day(data.get("starts")) == day:
                place = f" at {data['location']}" if data.get("location") else ""
                entries.append(_text(f"{str(data.get('starts'))[11:16]} {event.get('title', '')}{place} (calendar)"))
        if day == last and fields.get("ends"):
            entries.append(f"Trip ends: {_text(fields.get('ends'))}")
        body = "".join(f"<li>{entry}</li>" for entry in entries) or "<li>Nothing recorded for this day.</li>"
        days.append(f"<li><strong>Day {number + 1}, {day.strftime('%a')} {day.isoformat()}</strong><ul>{body}</ul></li>")
    more = f"<p>{total - MAX_DAYS} later day(s) not shown.</p>" if total > MAX_DAYS else ""
    missing = "<p role='status'>Calendar records were not returned, so calendar events are not included.</p>" if events is None else ""
    return f"<h3>Itinerary</h3>{missing}<ol class='itinerary'>{''.join(days)}</ol>{more}"


def trips_section(listing: dict[str, Any] | None, events: dict[str, Any] | None = None, selected: str = "") -> str:
    """Trip cards from the owner's own travel records; the chosen card opens its day-by-day itinerary and checklist. Read only."""
    head = "<h2>Your trips</h2>"
    if listing is None:
        return head + "<p role='status'>Trips are not shown: the Core did not return travel records (check the Travel permission in Settings).</p>"
    trips = sorted(listing.get("records") or [], key=lambda row: str((row.get("fields") or {}).get("starts", "")))
    if not trips:
        return head + "<p>No trip records yet.</p>"
    chosen = next((row for row in trips if row.get("id") == selected), trips[0])
    cards = ""
    for row in trips:
        data = row.get("fields") or {}
        current = " aria-current='true'" if row is chosen else ""
        done = sum(data.get(name) == "yes" for name, _ in CHECKLIST)
        cards += (
            f"<a class='card' href='/travel?trip={_text(row.get('id'))}'{current}><strong>{_text(row.get('title'))}</strong>"
            f"<br>{_text(str(data.get('starts', ''))[:10])} to {_text(str(data.get('ends') or 'not recorded')[:10])}"
            f"<br>{_text(str(data.get('journey_status') or 'status not recorded').replace('_', ' '))} &middot; {done} of {len(CHECKLIST)} checks</a>"
        )
    data = chosen.get("fields") or {}
    note = f"<p>Note: {_text(data['note'])}</p>" if data.get("note") else ""
    more = "<p><small>Only the first page of trip records is shown.</small></p>" if listing.get("next_cursor") else ""
    return (
        f"{head}<div class='stats'>{cards}</div>{more}<section aria-label='Selected trip'><h2>{_text(chosen.get('title'))}</h2>{note}"
        + _timeline(data, None if events is None else list(events.get("records") or []))
        + _checklist(data)
        + "</section>"
    )


def _offer(offer: dict[str, Any]) -> str:
    """Every term as the Core reports it; amounts stay whole minor units."""
    currency, fee = offer.get("currency", ""), offer.get("refund_fee_minor")
    rows = (
        ("Itinerary", offer.get("itinerary")),
        ("Provider", offer.get("provider")),
        ("Quote ID", offer.get("id")),
        ("Total price, all fees included (minor units)", f"{offer.get('total_minor')} {currency}"),
        ("Total price, exact", _amount(offer.get("total_minor"), currency)),
        ("Travellers", offer.get("travellers")),
        ("Quote expires", offer.get("expires_at")),
        ("Refund terms", _REFUNDS.get(str(offer.get("refund_policy")), "Refund terms are unknown")),
        ("Refund fee (minor units)", f"{fee} {currency}" if fee is not None else "none reported"),
        ("Refund possible before", offer.get("refund_before") or "none reported"),
    )
    body = "".join(f"<tr><th>{_text(name)}</th><td>{_text(value)}</td></tr>" for name, value in rows)
    return f"<table><tbody>{body}</tbody></table><p>This is a preview only. Nothing was booked or paid.</p>"


def _booking_section(quote_id: str, preview: dict[str, Any] | None, notice: str) -> str:
    shown = ""
    if preview is not None:
        offer = preview.get("offer")
        if preview.get("status") == "reported_offer" and isinstance(offer, dict):
            shown = _offer(offer)
        else:
            notice = _BOOKING_STATES.get(str(preview.get("status")), _BOOKING_STATES["unavailable"])
    return (
        "<h2>Booking preview</h2><p>Enter the quote ID of the itinerary you chose. This only reads the quote; it cannot book or pay.</p>"
        + (f"<p role='status'>{_text(notice)}</p>" if notice else "")
        + shown
        + f"<form method='post' action='{BOOKING_PATH}'>"
        f"<label>Quote ID <input name='quote_id' required maxlength='80' value='{_text(quote_id)}'></label>"
        "<button type='submit'>Preview booking</button></form>"
    )


def travel_page(
    values: dict[str, str],
    result: dict[str, Any] | None,
    connected: bool,
    *,
    quote_id: str = "",
    preview: dict[str, Any] | None = None,
    booking_notice: str = "",
    trips: str = "",
) -> bytes:
    if not connected:
        body = NOT_CONNECTED
    elif result is None:
        body = (
            "<p>Enter at least two options with whole amounts in minor units (cents), then compare. "
            "Each Entry, Diet and Access must be not checked, reviewed or concern.</p>"
            if result is None and values.get("id1") is not None and values.get("route_minor1") is not None
            else "<p>Enter at least two options with whole amounts in minor units (cents), then compare.</p>"
        ) + _form(values)
    else:
        lowest = ", ".join(_text(i) for i in result.get("lowest_cost_ids", [])) or "none"
        currency = result.get("currency") or values.get("currency", "").strip().upper()
        rows = "".join(
            f"<tr><td>{_text(o['id'])}</td><td>{_text(o['total_minor'])}</td><td>{_text(o['remaining_budget_minor'])}</td>"
            f"<td>{_text(_amount(o['total_minor'], currency))}</td><td>{_text(_amount(o['remaining_budget_minor'], currency))}</td>"
            f"<td>{_text(', '.join(o.get('missing', [])) or '-')}</td></tr>"
            for o in result.get("options", [])
        )
        body = (
            f"<p>Lowest cost: {lowest}. Status: {_text(result.get('status', ''))}. Totals are computed by code on this computer from the amounts you entered.</p>"
            f"<table><thead><tr><th>Option</th><th>Total</th><th>Left in budget</th><th>Total, exact</th><th>Left, exact</th><th>Missing</th></tr></thead><tbody>{rows}</tbody></table>"
            + _form(values)
        )
    if connected:
        body += _booking_section(quote_id, preview, booking_notice)
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Travel</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('travel')}<h1>Travel</h1>{trips}{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def compare(post: Post | None, form: dict[str, str]) -> tuple[dict[str, str], dict[str, Any] | None]:
    """Validate the form and ask the Core to compare. Returns (values for the form, the Core's reply or None)."""
    if post is None:
        return form, None
    request = request_from_form(form)
    if request is None:
        return form, None
    reply = post("/v1/travel/compare", request)
    if not isinstance(reply, dict) or reply.get("status") != "supplied_quotes_only" or "options" not in reply:
        return form, None
    return form, reply


def overview(fetch: Callable[[str], dict[str, Any] | None] | None, selected: str = "") -> bytes:
    """The Travel page as first opened: the owner's recorded trips, then the comparison and booking preview."""
    if fetch is None:
        return travel_page({}, None, connected=False)
    listing = fetch(TRIPS_PATH)
    events = fetch(CALENDAR_PATH) if listing and listing.get("records") else None
    return travel_page({}, None, True, trips=trips_section(listing, events, selected))


def booking(post: Post | None, form: dict[str, str]) -> tuple[int, bytes]:
    """One read-only booking preview: the quote ID is checked here, the offer and its terms come from the Core."""
    if post is None:
        return 200, travel_page({}, None, connected=False)
    quote_id = form.get("quote_id", "").strip()
    if not QUOTE_ID.fullmatch(quote_id):
        return 200, travel_page({}, None, True, booking_notice="That quote ID is not valid, so nothing was requested.")
    reply = post(CORE_BOOKING_PATH, {"quote_id": quote_id})
    if not isinstance(reply, dict):
        return 200, travel_page({}, None, True, quote_id=quote_id, booking_notice="The Core did not answer with a quote.")
    return 200, travel_page({}, None, True, quote_id=quote_id, preview=reply)
