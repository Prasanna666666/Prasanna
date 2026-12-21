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

Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]
OPTIONS = 3  # the form offers three option rows; two or more are needed to compare
MAX_MINOR = 999_999_999  # the Core's limit for an amount in minor units
MIN_OPTIONS = 2
DIGITS = re.compile(r"[0-9]+")
CURRENCY_LENGTH = 3
FIELDS = ("route_minor", "stay_minor", "other_minor")
NOT_CONNECTED = "<p>Travel comparison needs the Core. Start the Core and sign this website in as its owner.</p>"


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _minor(raw: str) -> int | None:
    raw = raw.strip()
    if raw == "":
        return None
    if not DIGITS.fullmatch(raw):  # ASCII digits only: str.isdigit() accepts characters such as superscripts that int() refuses
        return -1
    return int(raw) if int(raw) <= MAX_MINOR else -1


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
        if any(v == -1 for v in values.values()):
            return None
        options.append(
            {
                "id": option_id,
                **values,
                "entry": form.get(f"entry{index}", "").strip()[:40] or "none",
                "diet": form.get(f"diet{index}", "").strip()[:40] or "none",
                "access": form.get(f"access{index}", "").strip()[:40] or "none",
            }
        )
    if len(currency) != CURRENCY_LENGTH or not currency.isalpha() or budget == -1 or len(options) < MIN_OPTIONS:
        return None
    return {"currency": currency, "budget_minor": budget, "options": options}


def _form(values: dict[str, str]) -> str:
    rows = []
    for index in range(1, OPTIONS + 1):
        cells = "".join(
            f"<label>{_text(name)} <input name='{name}{index}' value='{_text(values.get(name + str(index), ''))}' maxlength='32'></label> "
            for name in ("id", "route_minor", "stay_minor", "other_minor", "entry", "diet", "access")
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
        body = "<p>Enter at least two options with whole amounts in minor units (cents), then compare.</p>" + _form(values)
    else:
        lowest = ", ".join(_text(i) for i in result.get("lowest_cost_ids", [])) or "none"
        rows = "".join(
            f"<tr><td>{_text(o['id'])}</td><td>{_text(o['total_minor'])}</td><td>{_text(o['remaining_budget_minor'])}</td><td>{_text(', '.join(o.get('missing', [])) or '-')}</td></tr>"
            for o in result.get("options", [])
        )
        body = (
            f"<p>Lowest cost: {lowest}. Status: {_text(result.get('status', ''))}. Totals are computed by the Core from the amounts you entered.</p>"
            f"<table><thead><tr><th>Option</th><th>Total</th><th>Left in budget</th><th>Missing</th></tr></thead><tbody>{rows}</tbody></table>" + _form(values)
        )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Travel</title><style>body{font-family:system-ui,sans-serif;margin:16px;max-width:960px}"
        "fieldset{margin:8px 0}input{margin:2px 4px;max-width:9em}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ccc;padding:6px;text-align:left}</style></head>"
        f"<body><h1>Travel</h1><p><a href='/home'>Home</a></p>{body}</body></html>"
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
