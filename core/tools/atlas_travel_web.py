"""The Travel screen of the local website (SCR-01): compare the owner's own trip options against a budget, and preview one quoted booking.

The booking preview (TRV-02) sends a quote ID to the Core's `/v1/travel/booking-preview` and shows the connected provider's exact offer.
It is read only: this page has no way to book or pay.

The owner types each option's amounts (in minor units, e.g. cents). The website sends them to the Core's `/v1/travel/compare`
(signed, enrolled owner client), which computes totals and remaining budget by code and reports the lowest-cost options.
No live fares, no provider lookups: the figures are only what the owner supplied. Everything shown is escaped.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from html import escape
from types import SimpleNamespace
from typing import Any

import atlas_page_web
import atlas_trip_workspace as trip_plan
from atlas_shell import PLUG, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core import trip_destination_chat
from atlas_core.travel_itinerary import conflicts

Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]

OPTIONS = 3  # the form offers three option rows; two or more are needed to compare
MAX_MINOR = 999_999_999  # the Core's limit for an amount in minor units
MIN_OPTIONS = 2
DIGITS = re.compile(r"[0-9]+")
CURRENCY_LENGTH = 3
FIELDS = ("route_minor", "stay_minor", "other_minor")
# What the page asks for, in the currency itself: (form name, the older whole-minor-unit name, label).
COSTS = (("route", "route_minor", "Getting there"), ("stay", "stay_minor", "Stay"), ("other", "other_minor", "Other costs"))
MAJOR = re.compile(r"[0-9]{1,7}(\.[0-9]{1,2})?")
CHECKS = ("not_checked", "reviewed", "concern")  # the Core's entry, diet and access values (TripCompareRequest in the 1.1 contract)
BOOKING_PATH = "/travel/booking-preview"
TRIPS_PATH, CALENDAR_PATH = "/v1/records/travel", "/v1/records/calendar"
# ISO 4217 currencies whose minor unit is 1/100. For any other code only the whole minor units are shown: the decimal place is not assumed.
TWO_DECIMALS = frozenset({"AUD", "CAD", "CHF", "CNY", "DKK", "EUR", "GBP", "HKD", "INR", "NOK", "NZD", "SEK", "SGD", "USD"})
MAX_DAYS = 31
CHECKLIST = (("route_checked", "Route"), ("stay_checked", "Stay"), ("documents_checked", "Documents"), ("budget_checked", "Budget"))
CORE_BOOKING_PATH = "/v1/travel/booking-preview"
QUOTE_ID = re.compile(r"[A-Za-z0-9._-]{1,80}")
CORE_EVIDENCE_PATH = "/v1/travel/evidence"
ASSUME_PATH = "/travel/assumptions"  # the owner's travellers and cancellation day; recomputes, saves nothing
MAX_TRAVELLERS = 20
TICK_PATH, UNDO_PATH = "/travel/tick", "/travel/undo"  # the owner's own ticks on a saved trip, each one reviewable and undoable
ACTION_PATHS = frozenset({TICK_PATH, UNDO_PATH, ASSUME_PATH}) | trip_plan.POSTS
TRIP_ID = re.compile(r"[A-Za-z0-9._-]{1,120}")
VERSION = re.compile(r"[0-9]{1,9}")
NONCE = re.compile(r"[0-9a-f]{32}")
ACTION_ID = re.compile(r"[0-9a-f]{16}")
PACK_ITEM = re.compile(r"[0-9]{1,4}")  # a packing row's line number in the saved list
MAX_PAGES = 10  # trip records are followed page by page, as the admin records are, until the trip is found
CHECK_LABELS = dict(CHECKLIST)
REFUSED = "That tick is not valid, so nothing was ticked."
UNKNOWN_ITEM = "That item is not on this trip's checklist, or it is already ticked. Nothing was ticked."
STALE = "The trip changed since this page was opened, so nothing was ticked. Open the trip again."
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


def _major(raw: str, currency: str) -> int | None:
    """An amount typed in the currency itself, as exact whole minor units; -1 when it is not an amount this currency can hold exactly."""
    raw = raw.strip()
    if raw == "":
        return None
    if currency not in TWO_DECIMALS or not MAJOR.fullmatch(raw) or not raw.isascii():
        return -1
    minor = int(Decimal(raw).scaleb(2))
    return minor if minor <= MAX_MINOR else -1


def _value(form: dict[str, str], name: str, minor_name: str, currency: str) -> int | None:
    """The amount field as minor units: the whole-minor-unit name when the request used it, otherwise the amount in the currency."""
    return _minor(form[minor_name]) if minor_name in form else _major(form.get(name, ""), currency)


def _check(raw: str) -> str | None:
    """A form value must be one of the Core's check values; a blank one means not checked (review finding 2)."""
    value = raw.strip() or "not_checked"
    return value if value in CHECKS else None


def request_from_form(form: dict[str, str]) -> dict[str, Any] | None:
    """The Core's TripCompareRequest, or None when the form is not a valid comparison (fewer than two options, or a bad amount)."""
    currency = form.get("currency", "").strip().upper()
    budget = _value(form, "budget", "budget_minor", currency)
    options = []
    for index in range(1, OPTIONS + 1):
        option_id = form.get(f"id{index}", "").strip()
        if not option_id:
            continue
        values = {minor: _value(form, f"{name}{index}", f"{minor}{index}", currency) for name, minor, _label in COSTS}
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
    # A request that carried whole minor units is shown again as it was typed; otherwise the owner types amounts in the currency.
    minor = any(key == "budget_minor" or "_minor" in key for key in values)
    currency = values.get("currency", "EUR").strip().upper() or "EUR"
    unit = f"in cents of {currency}" if minor else currency

    def field(label: str, name: str, decimal: bool = True) -> str:
        mode = " inputmode='decimal'" if decimal else ""
        return f"<label>{_text(label)} <input name='{name}' value='{_text(values.get(name, ''))}' maxlength='32'{mode}></label> "

    rows = []
    for index in range(1, OPTIONS + 1):
        cells = field("Name", f"id{index}", False) + "".join(
            field(f"{label} ({unit})", f"{short_minor if minor else name}{index}") for name, short_minor, label in COSTS
        )
        cells += "".join(
            f"<label>{label} <select name='{name}{index}'>"
            + "".join(
                f"<option value='{choice}'{' selected' if values.get(name + str(index), 'not_checked') == choice else ''}>{choice.replace('_', ' ')}</option>"
                for choice in CHECKS
            )
            + "</select></label> "
            for name, label in (("entry", "Entry rules"), ("diet", "Diet"), ("access", "Access"))
        )
        rows.append(f"<fieldset><legend>Option {index}</legend>{cells}</fieldset>")
    return (
        "<form method='post' action='/travel/compare'>"
        f"<label>Currency <input name='currency' value='{_text(values.get('currency', 'EUR'))}' maxlength='3'></label> "
        + field(f"Budget ({unit})", "budget_minor" if minor else "budget")
        + "".join(rows)
        + "<button type='submit'>Compare</button></form>"
    )


def _bars(result: dict[str, Any], currency: str) -> str:
    """Each option's total as a bar against the largest total, so the difference is seen before the table is read."""
    totals = [(o["id"], o["total_minor"]) for o in result.get("options", []) if type(o.get("total_minor")) is int]
    top = max((total for _id, total in totals), default=0)
    if top <= 0:
        return ""
    rows = "".join(
        f"<li><span>{_text(name)}</span> <meter min='0' max='{top}' value='{total}' aria-label='Total for {_text(name)}: {_text(_amount(total, currency))}'></meter> "
        f"<strong>{_text(_amount(total, currency))}</strong></li>"
        for name, total in totals
    )
    return f"<ul class='option-bars' aria-label='Totals compared'>{rows}</ul>"


def _compare_fold(values: dict[str, str], opened: bool) -> str:
    return f"<details class='compare'{' open' if opened else ''}><summary>Compare options by cost</summary>{_form(values)}</details>"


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


def _tick_form(trip_id: str, version: str, item: str, label: str) -> str:
    """One owner tick: the trip, the version the page showed, the item and a fresh nonce for the Action Gateway's idempotency key."""
    return (
        f"<form method='post' action='{TICK_PATH}' class='inline'>"
        f"<input type='hidden' name='trip' value='{_text(trip_id)}'><input type='hidden' name='version' value='{version}'>"
        f"<input type='hidden' name='item' value='{item}'><input type='hidden' name='nonce' value='{secrets.token_hex(16)}'>"
        f"<button type='submit'>Tick {_text(label)}</button></form>"
    )


def _checklist(fields: dict[str, Any], trip_id: str = "", version: str = "") -> str:
    tickable = bool(TRIP_ID.fullmatch(trip_id) and VERSION.fullmatch(version))  # ticks are offered only for a saved trip with a version
    done = sum(fields.get(name) == "yes" for name, _ in CHECKLIST)
    words = {"yes": "checked", "no": "not checked"}
    items = "".join(
        f"<li>{'&#10003;' if fields.get(name) == 'yes' else '&#9675;'} {label}: {words.get(str(fields.get(name)), 'not recorded')}"
        + (_tick_form(trip_id, version, f"check:{name}", label) if tickable and fields.get(name) != "yes" else "")
        + "</li>"
        for name, label in CHECKLIST
    )
    packing = []
    for number, line in enumerate(str(fields.get("packing_checklist") or "").split("\n")):
        parts = line.split("\t")
        if len(parts) > 1:
            where = f" ({parts[1]})" if len(parts) > 2 else ""  # noqa: PLR2004 - marker, section, name
            tick = _tick_form(trip_id, version, f"pack:{number}", parts[-1]) if tickable and parts[0] == "0" and len(parts) in (2, 3) else ""
            packing.append(f"<li>{'&#10003; packed' if parts[0] == '1' else '&#9675; to pack'}: {_text(parts[-1] + where)}{tick}</li>")
    packed = sum("&#10003;" in item for item in packing)
    listing = (
        f"<p>Packing: {packed} of {len(packing)} packed.</p><ul class='checks'>{''.join(packing)}</ul>" if packing else "<p>No packing list is recorded.</p>"
    )
    return (
        f"<h3>Booking and budget checklist</h3><p><progress max='{len(CHECKLIST)}' value='{done}'></progress> {done} of {len(CHECKLIST)} checks done</p>"
        f"<p>Booking: {_text(fields.get('booking') or 'none recorded')}</p><ul class='checks'>{items}</ul>{listing}"
        "<p><small>A trip record holds no amounts. Exact totals come from the option comparison and the booking preview below.</small></p>"
    )


def _time(stamp: object) -> str:
    """The clock time and offset of a record's own timestamp; the day it falls on is already the day's heading. Anything else is shown as recorded."""
    found = re.fullmatch(r"[0-9-]{10}T([0-9]{2}:[0-9]{2})(?::[0-9.]+)?(Z|[+-][0-9]{2}:[0-9]{2})", str(stamp))
    return f"{found[1]} (UTC{'' if found[2] in ('Z', '+00:00') else found[2]})" if found else str(stamp)


def _timeline(fields: dict[str, Any], events: list[dict[str, Any]] | None, events_more: bool = False) -> str:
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
            entries.append(f"Trip starts: {_text(_time(fields.get('starts')))}")
        for event in events or []:
            data = event.get("fields") or {}
            if _day(data.get("starts")) == day:
                place = f" at {data['location']}" if data.get("location") else ""
                entries.append(_text(f"{str(data.get('starts'))[11:16]} {event.get('title', '')}{place} (calendar)"))
        if day == last and fields.get("ends"):
            entries.append(f"Trip ends: {_text(_time(fields.get('ends')))}")
        body = "".join(f"<li>{entry}</li>" for entry in entries) or "<li>Nothing recorded for this day.</li>"
        days.append(f"<li><strong>Day {number + 1}, {day.strftime('%a')} {day.isoformat()}</strong><ul>{body}</ul></li>")
    more = f"<p>{total - MAX_DAYS} later day(s) not shown.</p>" if total > MAX_DAYS else ""
    missing = "<p role='status'>Calendar records were not returned, so calendar events are not included.</p>" if events is None else ""
    capped = "<p role='status'>Showing the first calendar events only; more events exist and are not shown here.</p>" if events_more else ""
    return f"<h3>Itinerary</h3>{missing}{capped}<ol class='itinerary'>{''.join(days)}</ol>{more}"


def assumptions(form: dict[str, str]) -> dict[str, Any]:
    """The request for the Core's evidence figures; an unreadable value falls back to one traveller and no cancellation day."""
    asked: dict[str, Any] = {"travellers": 1}
    raw = form.get("travellers", "")
    if DIGITS.fullmatch(raw) and 1 <= int(raw) <= MAX_TRAVELLERS:
        asked["travellers"] = int(raw)
    day = _day(form.get("cancel_on", ""))
    if day is not None and day.isoformat() == form.get("cancel_on"):
        asked["cancel_on"] = day.isoformat()
    return asked


_CANCEL = {
    "nonrefundable": "the document says it cannot be refunded",
    "window_passed": "the stated refund window has passed; what is refunded after it is not stated",
    "unknown": "the document does not say what is refunded",
}


def evidence_section(evidence: dict[str, Any] | None, asked: dict[str, Any], trip_id: str = "") -> str:
    """SCR-05: what the owner's own quotes and bookings cost and refund, under editable assumptions, each with its document lines."""
    head = "<section id='evidence'><h2>Quotes and bookings in your documents</h2>"
    if evidence is None:
        return head + "<p role='status'>The Core did not return them.</p></section>"
    if evidence.get("state") == "off":
        return head + "<p>Atlas may not read your documents, so none are shown. <a href='/consent'>Change what Atlas may read</a>.</p></section>"
    form = (
        f"<form method='post' action='{ASSUME_PATH}'><input type='hidden' name='trip' value='{_text(trip_id)}'>"
        f"<label>Travellers <input name='travellers' type='number' min='1' max='{MAX_TRAVELLERS}' value='{_text(asked.get('travellers', 1))}' required></label>"
        f"<label>If cancelled on <input name='cancel_on' type='date' value='{_text(asked.get('cancel_on', ''))}'></label>"
        "<button type='submit'>Recalculate</button></form>"
    )
    rows = []
    for quote in evidence.get("quotes") or []:
        unit = quote["currency"]
        basis = f"{quote['stated']} {unit} per person x {evidence['travellers']}" if quote["per_person"] else "one stated total"
        refund = ""
        if quote["cancellation"] == "refundable":
            refund = f"Refund {quote['refund']} {unit}, you lose {quote['loss']} {unit}"
        elif quote["cancellation"] == "nonrefundable":
            refund = f"You lose {quote['loss']} {unit}: {_CANCEL['nonrefundable']}"
        elif quote["cancellation"] in _CANCEL:
            refund = f"Refund unknown: {_CANCEL[quote['cancellation']]}"
        lines = "".join(f"<li>Line {_text(line['number'])}: {_text(line['text'])}</li>" for line in quote["lines"])
        lowest = " <strong>Lowest quote in this currency</strong>" if quote["source_id"] in evidence.get("lowest_ids", []) else ""
        rows.append(
            f"<li class='card'><h3>{_text(quote['provider'] or quote['name'])}</h3><p>{_text(quote['kind'])}: <b>{_text(quote['total'])} {_text(unit)}</b> "
            f"({_text(basis)}){lowest}</p>"
            + (f"<p>{_text(refund)}</p>" if refund else "")
            + f"<details><summary>Source: {_text(quote['name'])}</summary><ul>{lines}</ul></details></li>"
        )
    unread = "".join(f"<li>{_text(p['name'])} ({_text(p['kind'])})</li>" for p in evidence.get("unread") or [])
    body = f"<ul>{''.join(rows)}</ul>" if rows else "<p>No travel quote or booking confirmation with one clear price was found.</p>"
    if unread:
        body += f"<p>Not read clearly, so no figure is shown:</p><ul>{unread}</ul>"
    if evidence.get("state") == "partial":
        body += "<p>Some documents are still being read, so this list may be incomplete.</p>"
    return head + "<p>Figures are computed by code from the lines shown. Currencies are not converted or added.</p>" + form + body + "</section>"


def trips_section(listing: dict[str, Any] | None, selected: str = "", *, today: date | None = None) -> str:
    """Trips as visual cards only: upcoming or underway first, then past, not taken or undated. No forms and no text paragraphs.
    The card whose id is `selected` is marked as the current one. Read only."""
    if listing is None:
        return "<div class='notice' role='status'>Trips are not shown: the Core did not return travel records (check the Travel permission in Settings).</div>"
    trips = sorted(listing.get("records") or [], key=lambda row: str((row.get("fields") or {}).get("starts", "")))
    today = today or datetime.now(UTC).astimezone().date()

    def future(row: dict[str, Any]) -> bool:
        fields = row.get("fields") or {}
        end = _day(fields.get("ends")) or _day(fields.get("starts"))
        return bool(end is not None and end >= today and fields.get("journey_status") not in {"visited", "not_taken"})

    cards = []
    for row in [r for r in trips if future(r)] + [r for r in trips if not future(r)][::-1]:
        data = row.get("fields") or {}
        current = " current" if str(row.get("id")) == selected else ""
        done = sum(data.get(name) == "yes" for name, _ in CHECKLIST)
        status = _text(str(data.get("journey_status") or "status not recorded").replace("_", " "))
        cards.append(
            f"<article class='trip-card{current}'><h3>{_text(row.get('title'))}</h3>"
            f"<span class='dates'>{_text(str(data.get('starts', ''))[:10])} to {_text(str(data.get('ends') or 'not recorded')[:10])}</span>"
            f"<span class='status'>{status} &middot; {done} of {len(CHECKLIST)} checks</span></article>"
        )
    if not cards:
        return "<div class='trip-cards' role='status'>No trip records yet.</div>"
    more = "<div class='notice'>Only the first page of trip records is shown.</div>" if listing.get("next_cursor") else ""
    return f"<section class='trip-cards' aria-label='Trips'>{''.join(cards)}</section>{more}"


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
    """Render the travel page from the form values, the result and the optional parts given."""
    if not connected:
        body = NOT_CONNECTED
    elif result is None:
        tried = bool(values.get("id1") or values.get("id2"))
        hint = "Give at least two options a different name and an amount. Each Entry rules, Diet and Access is not checked, reviewed or concern."
        body = (f"<p role='status'>{hint}</p>" if tried else "") + _compare_fold(values, tried)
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
            f"{_bars(result, str(currency))}<table><thead><tr><th>Option</th><th>Total</th><th>Left in budget</th><th>Total, exact</th><th>Left, exact</th><th>Missing</th></tr></thead><tbody>{rows}</tbody></table>"
            + _compare_fold(values, True)
        )
    if connected:
        body += _booking_section(quote_id, preview, booking_notice)
        if trips:
            import atlas_travel_research_web as travel_research

            body += travel_research.form()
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


def overview(fetch: Callable[[str], dict[str, Any] | None] | None, selected: str = "", notice: str = "") -> bytes:
    """The Travel page: the owner's trips as cards, then the map from GET /v1/pages/travel (its pins are the Core's map items).
    No forms are drawn here. `notice` is already-escaped HTML shown above the cards."""
    if fetch is None:
        return travel_page({}, None, connected=False)
    listing = fetch(TRIPS_PATH)
    chosen = next((row for row in (listing or {}).get("records") or [] if selected and str(row.get("id")) == selected), None)
    if chosen is not None:
        return trip_page(fetch, chosen, notice)
    body = notice + trips_section(listing, selected)
    body += atlas_page_web.block(SimpleNamespace(fetch=fetch), "travel")
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Travel</title><style>" + _CSS + atlas_page_web.PAGE_CSS + TRIP_CSS + "</style></head>"
        f"<body>{open_shell('travel')}<h1>Travel</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def _overlaps(fields: dict[str, Any]) -> str:
    """The stops of the trip that run into each other, by name; nothing when there are none or the plan cannot be read."""
    try:
        rows = json.loads(fields.get("itinerary_plan") or "[]")
        titles = {str(row["id"]): str(row["title"]) for row in rows}
        pairs = [
            f"{titles[found['first']]} and {titles[found['second']]} {'overlap' if found['kind'] == 'overlap' else 'are very close'}"
            for found in conflicts(rows)
        ]
    except (ValueError, KeyError, TypeError):
        return ""
    return "".join(f"<p class='clash' role='alert'>{_text(pair)}</p>" for pair in pairs)


def trip_page(fetch: Callable[[str], dict[str, Any] | None], trip: dict[str, Any], notice: str = "") -> bytes:
    """One trip: its days with what the calendar holds for them, and what is ready. A tick is the only control."""
    fields = trip.get("fields") or {}
    events = fetch(CALENDAR_PATH)
    days = _timeline(fields, None if events is None else events.get("records") or [], bool((events or {}).get("next_cursor")))
    ready = _checklist(fields, str(trip.get("id", "")), str(trip.get("version", "")))
    first, last = _day(fields.get("starts")), _day(fields.get("ends"))
    span = f"{first.day} {first.strftime('%B')} – {last.day} {last.strftime('%B %Y')}" if first and last else ""
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_text(trip.get('title'))}</title><style>" + _CSS + ONE_TRIP_CSS + "</style></head>"
        f"<body>{open_shell('travel')}<a class='back' href='/pages/travel'>‹ Travel</a><h1>{_text(trip.get('title'))}</h1><p class='span'>{span}</p>{_overlaps(fields)}{notice}"
        f"<div class='page one-trip'><section>{days}</section><section>{ready}</section></div>{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


ONE_TRIP_CSS = (
    ".clash{margin:0 0 18px;padding:10px 16px;border-radius:14px;background:var(--accent-soft);font-weight:600;width:fit-content}.span{margin:-6px 0 22px;color:var(--muted);font-size:1.05rem}.one-trip{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr);gap:18px;align-items:start}"
    ".one-trip>section{padding:24px 28px;border-radius:28px;background:var(--surface);box-shadow:var(--lift)}.one-trip h3{margin:0 0 14px;font-size:1rem}"
    ".one-trip :is(ul,ol){margin:0;padding:0;list-style:none}.itinerary>li{position:relative;padding:0 0 20px 26px;border-left:2px solid var(--line);margin-left:6px}"
    ".itinerary>li:last-child{padding-bottom:0}.itinerary>li::before{content:'';position:absolute;left:-7px;top:5px;width:12px;height:12px;border-radius:50%;background:var(--accent)}"
    ".itinerary ul li{color:var(--muted);margin-top:4px}.checks li{display:flex;align-items:center;justify-content:space-between;gap:10px;min-height:46px;border-top:1px solid var(--line)}"
    ".checks form{margin:0}.checks button{min-height:36px;padding:0 14px;border-radius:99px;background:var(--accent-soft);color:var(--accent);box-shadow:none}"
    "@media (max-width:820px){.one-trip{grid-template-columns:1fr}}"
)

TRIP_CSS = (
    ".trip-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px;margin:0 0 24px}"
    ".trip-card{border:1px solid var(--line);border-radius:10px;padding:14px;display:grid;gap:6px;background:var(--surface)}"
    ".trip-card.current{border-color:var(--accent)}.trip-card h3{margin:0;font-size:16px}"
    ".trip-card .dates{color:var(--muted);font-size:14px}.trip-card .status{color:var(--accent);font-size:13px}"
)


def _notice(text: str, extra: str = "") -> str:
    return f"<div class='notice' role='status'>{_text(text)}</div>{extra}"


def _trip(fetch: Callable[[str], dict[str, Any] | None], trip_id: str) -> dict[str, Any] | None:
    """The owner's own trip record with this id, read page by page; None when it is not there or the Core did not answer."""
    path = TRIPS_PATH
    for _ in range(MAX_PAGES):
        listed = fetch(path)
        if not isinstance(listed, dict) or not isinstance(listed.get("records"), list):
            return None
        found = next((row for row in listed["records"] if isinstance(row, dict) and row.get("id") == trip_id), None)
        if found is not None:
            return found
        if not listed.get("next_cursor"):
            return None
        path = f"{TRIPS_PATH}?cursor={listed['next_cursor']}"
    return None


def _change(fields: dict[str, Any], item: str) -> tuple[dict[str, str], str] | None:
    """The one field change a tick makes, and the item's label. None when the item is not on this trip's checklist or is already ticked.
    A packing row is named by its line number and changes only its marker (0 to 1); the Core checks the whole list again on save."""
    kind, _, key = item.partition(":")
    if kind == "check" and key in CHECK_LABELS and fields.get(key) != "yes":
        return {key: "yes"}, CHECK_LABELS[key]
    if kind == "pack" and PACK_ITEM.fullmatch(key):
        lines = str(fields.get("packing_checklist") or "").split("\n")
        number = int(key)
        if number < len(lines):
            parts = lines[number].split("\t")
            if len(parts) in (2, 3) and parts[0] == "0":
                lines[number] = "1" + lines[number][1:]
                return {"packing_checklist": "\n".join(lines)}, parts[-1]
    return None


def _receipt_time(link: Any, action_id: str) -> str:
    """The time the Action Gateway recorded for this change; the receipt holds no payload."""
    page = link.receipts_page(action_id=action_id)
    rows = page.get("receipts") if isinstance(page, dict) else None
    at = rows[0].get("at") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
    return str(at) if at else "time not recorded"


def trip_destination_reply(link: Any, question: str) -> str | None:
    """The chat's one-sentence trip destination. None when the sentence is not one (nothing is read). Otherwise the one line the owner
    reads: the trip's records are read page by page, the destination is written by `travel.edit` once, and nothing changes unless
    exactly one trip matches. Without the Travel grant nothing is read or changed."""
    today = datetime.now(UTC).astimezone().date()
    if link is None or trip_destination_chat.parse(question, today) is None:
        return None
    # The owner's own trip records are local and edited by the owner's typed sentence; "travel" is not a designable source type, so no
    # Travel grant can ever be on (the chat used to answer "grant is off" for every sentence). Nothing here leaves the app.
    granted = True
    rows: list[dict[str, Any]] = []
    path = TRIPS_PATH
    for _ in range(MAX_PAGES):
        listed = link.fetch(path)
        if not isinstance(listed, dict) or not isinstance(listed.get("records"), list):
            return "The trips could not be read, so nothing changed."
        for record in listed["records"]:
            if isinstance(record, dict):
                fields = record.get("fields") if isinstance(record.get("fields"), dict) else {}
                rows.append(
                    {
                        "id": record.get("id"),
                        "title": record.get("title"),
                        "starts": fields.get("starts"),
                        "destination": fields.get("destination"),
                        "version": record.get("version"),
                    }
                )
        if not listed.get("next_cursor"):
            break
        path = f"{TRIPS_PATH}?cursor={listed['next_cursor']}"
    outcome = trip_destination_chat.plan(question, rows, today, granted)
    if outcome is None or outcome.edit is None:
        return outcome.reply if outcome else None
    edit = outcome.edit
    value = link.travel_edit(
        {"id": edit.record_id, "expected_version": edit.expected_version, "fields": {"destination": edit.destination}}, "travel-dest-" + secrets.token_hex(16)
    )
    return outcome.reply if value and value.get("status") == "done" else "The trip changed or Atlas refused the edit, so nothing changed."


def _tick_result(link: Any, trip_id: str, version: str, item: str, nonce: str) -> tuple[str, str]:
    """(the notice, the extra HTML under it) for one tick. Nothing is sent unless every check passes."""
    if not (TRIP_ID.fullmatch(trip_id) and VERSION.fullmatch(version) and NONCE.fullmatch(nonce)):
        return REFUSED, ""
    record = _trip(link.fetch, trip_id)
    if record is None:
        return "That trip could not be read, so nothing was ticked.", ""
    if str(record.get("version")) != version:
        return STALE, ""
    change = _change(record.get("fields") or {}, item)
    if change is None:
        return UNKNOWN_ITEM, ""
    fields, label = change
    outcome = link.travel_edit({"id": trip_id, "expected_version": int(version), "fields": fields}, f"travel-tick-{nonce}")
    if outcome is None or outcome.get("status") != "done" or not ACTION_ID.fullmatch(str(outcome.get("action_id", ""))):
        return "Nothing was ticked: the trip changed or Atlas did not take it.", ""
    action_id = str(outcome["action_id"])
    undo_form = (
        f"<form method='post' action='{UNDO_PATH}'><input type='hidden' name='action_id' value='{action_id}'>"
        f"<input type='hidden' name='trip' value='{_text(trip_id)}'><button type='submit'>Undo this tick</button></form>"
        "<p><small>The change is also listed on the <a href='/actions'>Actions</a> page, with its undo.</small></p>"
    )
    return f"Ticked: {label}, at {_receipt_time(link, action_id)}.", undo_form


def tick(link: Any, form: dict[str, str]) -> tuple[int, bytes]:
    """One owner tick on a saved trip. The item must be on that trip's own checklist; the change goes through `travel.edit` with the version the page showed.
    Any other item, a stale version or a refused save changes nothing and says so."""
    if link is None:
        return 200, travel_page({}, None, connected=False)
    trip_id, version, item, nonce = (form.get(name, "") for name in ("trip", "version", "item", "nonce"))
    shown = trip_id if TRIP_ID.fullmatch(trip_id) else ""
    notice, extra = _tick_result(link, trip_id, version, item, nonce)
    return 200, overview(link.fetch, shown, _notice(notice, extra))


def undo(link: Any, form: dict[str, str]) -> tuple[int, bytes]:
    """Undo one tick by its action id. The Core reverses it only if it is still the trip's latest change."""
    if link is None:
        return 200, travel_page({}, None, connected=False)
    trip_id, action_id = form.get("trip", ""), form.get("action_id", "")
    shown = trip_id if TRIP_ID.fullmatch(trip_id) else ""
    if not ACTION_ID.fullmatch(action_id):
        return 200, overview(link.fetch, shown, _notice("That undo is not valid, so nothing was changed."))
    result = link.undo(action_id)
    if isinstance(result, dict) and result.get("status") == "done" and result.get("code") == "undone":
        notice = "Undone: the tick is back as it was."
    else:
        notice = "Nothing was undone: this change can no longer be undone here. Check the Actions page."
    return 200, overview(link.fetch, shown, _notice(notice))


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


def trip_action(link: Any, path: str, form: dict[str, str]) -> tuple[int, bytes]:
    """Send a trip action to the Core and return the status code and page bytes."""
    if link is None:
        return 200, travel_page({}, None, connected=False)
    post = getattr(link, "post", None)
    if path == ASSUME_PATH:
        shown = form.get("trip", "") if TRIP_ID.fullmatch(form.get("trip", "")) else ""
        return 200, overview(link.fetch, shown)
    if path == trip_plan.CREATE:
        trip_id, notice = trip_plan.create(link, form)
    else:
        trip_id = form.get("trip", "")
        record = _trip(link.fetch, trip_id) if TRIP_ID.fullmatch(trip_id) else None
        bookings = []
        if record is not None and post is not None and form.get("evidence") not in (None, "", "keep"):
            found = post(CORE_EVIDENCE_PATH, {"travellers": 1}) or {}
            bookings = [q for q in found.get("quotes", []) if q["kind"] == "booking"]
        notice = trip_plan.edit(link, record, form, bookings) if record is not None else "Trip not available. Nothing changed."
    return 200, overview(link.fetch, trip_id, _notice(notice))
