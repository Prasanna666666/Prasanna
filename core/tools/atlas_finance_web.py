"""The Finance screen of the local website (SCR-01): the Core's owner finance summary, shown as plain text.

The website never opens the finance store. It asks the Core, through `fetch`, for `/v1/finance/summary` (signed, enrolled owner client).
Every figure is computed by the Core; this page only shows them, escaped. Without a Core connection the page says so.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from typing import Any

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

Fetch = Callable[[str], dict[str, Any] | None]

NOT_CONNECTED = empty_state(
    "Finance is not connected",
    "Export your finance records on your Mac, then start the site with the records folder (see the README).",
    "/home",
    "Back to home",
)
_STATES = {"ready": "Ready", "empty": "No entries yet", "denied": "Not allowed by your finance grant"}
_SECTIONS = (
    ("planned_bills", "Planned bills"),
    ("recurring_charges", "Recurring charges"),
    ("cash_flow", "Cash flow"),
    ("months", "Months"),
)


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _rows(items: list[Any]) -> str:
    out = []
    for item in items:
        cells = "".join(f"<td>{_text(k)}: {_text(v)}</td>" for k, v in item.items()) if isinstance(item, dict) else f"<td>{_text(item)}</td>"
        out.append(f"<tr>{cells}</tr>")
    return "".join(out)


def finance_page(summary: dict[str, Any] | None) -> bytes:
    if summary is None:
        body = NOT_CONNECTED
    else:
        state = _STATES.get(summary.get("state", ""), "Unknown")
        parts = [
            f"<p>{_text(state)}. Currency: {_text(summary.get('currency', ''))}. Transactions: {_text(summary.get('transaction_count', 0))}. Figures are computed by code on this computer.</p>"
        ]
        for key, title in _SECTIONS:
            items = summary.get(key)
            if isinstance(items, list) and items:
                parts.append(f"<h2>{_text(title)}</h2><table><tbody>{_rows(items)}</tbody></table>")
        body = "".join(parts)
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Finance</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('finance')}<h1>Finance</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def finance_summary(fetch: Fetch | None) -> dict[str, Any] | None:
    if fetch is None:
        return None
    reply = fetch("/v1/finance/summary")
    if not isinstance(reply, dict) or "state" not in reply or "computed_by_code" not in reply:
        return None
    return reply
