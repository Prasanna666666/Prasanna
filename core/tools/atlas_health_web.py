"""The Health screen of the local website (SCR-01): the Core's owner health summary, shown as plain text.

The website never opens the health store. It asks the Core, through `fetch`, for `/v1/health/summary` (signed, enrolled owner client);
the Core applies the owner's grant and returns only counts, exact values and dates. Everything shown is escaped.
With no Core connection the page says so and nothing else happens.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from typing import Any

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

Fetch = Callable[[str], dict[str, Any] | None]  # path -> the Core's JSON reply, or None when the Core cannot answer

NOT_CONNECTED = empty_state(
    "Health is not connected", "Export your health records on your Mac, then start the site with the records folder (see the README).", "/home", "Back to home"
)
_STATES = {"ready": "Ready", "empty": "No readings yet", "denied": "Not allowed by your health grant"}


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _from(latest: dict[str, Any]) -> str:
    """The source the reading came from (for example an exported CSV), when the Core names one."""
    return f", from {_text(latest['source'])}" if latest.get("source") else ""


def _measure_row(item: dict[str, Any]) -> str:
    latest = item["latest"]
    rounded = " (rounded)" if item.get("average_is_rounded") else ""
    bases = ", ".join(_text(b) for b in item.get("bases", []))
    return (
        "<tr>"
        f"<td>{_text(item['measure'])}</td><td>{_text(item['unit'])}</td><td>{_text(item['count'])}</td>"
        f"<td>{_text(latest['date'])}: {_text(latest['value'])} ({_text(latest['basis'])}{_from(latest)})</td>"
        f"<td>{_text(item['minimum'])}</td><td>{_text(item['maximum'])}</td><td>{_text(item['average'])}{rounded}</td>"
        f"<td>{bases}</td></tr>"
    )


def health_page(summary: dict[str, Any] | None) -> bytes:
    if summary is None:
        body = NOT_CONNECTED
    else:
        state = _STATES.get(summary.get("state", ""), "Unknown")
        rows = "".join(_measure_row(item) for item in summary.get("measures", []))
        table = (
            "<table><thead><tr><th>Measure</th><th>Unit</th><th>Count</th><th>Latest</th><th>Min</th><th>Max</th><th>Average</th><th>Basis</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
            if rows
            else ""
        )
        body = f"<p>{_text(state)}. Readings: {_text(summary.get('reading_count', 0))}. Figures are computed by code on this computer.</p>{table}"
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Health</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('health')}<h1>Health</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def health_summary(fetch: Fetch | None) -> dict[str, Any] | None:
    """Ask the Core for the owner's health summary; None when there is no connection or the Core refuses."""
    if fetch is None:
        return None
    reply = fetch("/v1/health/summary")
    if not isinstance(reply, dict) or "measures" not in reply:
        return None
    return reply
