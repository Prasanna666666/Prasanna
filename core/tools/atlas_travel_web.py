"""The Travel screen of the local website (SCR-01): compare the owner's own trip options against a budget.

The owner types each option's amounts (in minor units, e.g. cents). The website sends them to the Core's `/v1/travel/compare`
(signed, enrolled owner client), which computes totals and remaining budget by code and reports the lowest-cost options.
No live fares, no provider lookups: the figures are only what the owner supplied. Everything shown is escaped.
"""

from __future__ import annotations

import re
from collections.abc import Callable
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


def travel_page(values: dict[str, str], result: dict[str, Any] | None, connected: bool) -> bytes:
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
        rows = "".join(
            f"<tr><td>{_text(o['id'])}</td><td>{_text(o['total_minor'])}</td><td>{_text(o['remaining_budget_minor'])}</td><td>{_text(', '.join(o.get('missing', [])) or '-')}</td></tr>"
            for o in result.get("options", [])
        )
        body = (
            f"<p>Lowest cost: {lowest}. Status: {_text(result.get('status', ''))}. Totals are computed by code on this computer from the amounts you entered.</p>"
            f"<table><thead><tr><th>Option</th><th>Total</th><th>Left in budget</th><th>Missing</th></tr></thead><tbody>{rows}</tbody></table>" + _form(values)
        )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Travel</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('travel')}<h1>Travel</h1>{body}{close_shell()}</body></html>"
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
