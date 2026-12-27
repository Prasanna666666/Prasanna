"""The photo timeline page of the local website (PHO-03): the Core's photo timeline, by month, shown as plain text.

The website never opens the photos index. It asks the Core, through `fetch`, for `/v1/photos/timeline` (signed, enrolled owner client);
the Core applies the owner's photos grant and returns metadata only: counts by month and the newest items' kind, time and pixel size,
never a file name, path or place. Everything shown is escaped. With no Core connection, or a refusal, the page says so and nothing else happens.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from html import escape
from typing import Any
from urllib.parse import quote_plus

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

Fetch = Callable[[str], dict[str, Any] | None]  # path -> the Core's JSON reply, or None when the Core cannot answer
PATH = "/v1/photos/timeline"
SHOWN = 100  # newest items listed under the months: the Core's page size (PHO-01: every photo the Core returns is listed, newest first)
DATE_SOURCE = {
    "exif": "date from the capture time in the photo",
    "file_modified": "date is the file's modified time, not a capture date",
    "unknown": "date unknown",
}  # PHO-02: where each date came from, or that it is unknown
MONTHS_SHOWN = 36  # the Core lists the newest 36 months; older ones are not in the reply (PHO-03: said on the page, never silent)

NOT_CONNECTED = empty_state(
    "The photo timeline is not available",
    "Turn on photos on the Get Started page and choose your photos folder; the Core then builds the timeline.",
    "/photos",
    "Back to photos",
)


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _row(row: dict[str, Any]) -> str:
    when = f"{_text(row['taken_at'])}: " if row.get("taken_at") else ""
    size = f", {_text(row['size'])}" if row.get("size") else ""
    source = f"; {DATE_SOURCE[row['date_source']]}" if row.get("date_source") in DATE_SOURCE else ""
    return f"<li>{when}{_text(row['kind'])}{size}{source}</li>"


def timeline_page(report: dict[str, Any] | None) -> bytes:
    """Render the timeline page from a metadata snapshot report, or show that the Core is not connected."""
    if report is None:
        body = NOT_CONNECTED
    elif report.get("state") != "metadata_snapshot":
        body = "<p>The photos folder could not be read just now. Try again in a moment.</p>"
    else:
        months = "".join(
            f"<tr><td>{_text(row['month'])}</td><td>{_text(row['photos'])}</td><td>{_text(row['videos'])}</td></tr>" for row in report.get("months", [])
        )
        latest = "".join(_row(row) for row in report.get("latest", [])[:SHOWN])
        more = _paging(report)
        capped = "<p>You have more photos than one timeline reads; the counts cover the newest part.</p>" if report.get("input_capped") else ""
        older = (
            f"<p>Only the newest {MONTHS_SHOWN} months are listed. Older months are not listed on this page.</p>"
            if len(report.get("months", [])) >= MONTHS_SHOWN
            else ""
        )
        body = (
            f"<p>Photos and videos counted: {_text(report.get('total_in_snapshot', 0))}. Months are in UTC.</p>{capped}{older}"
            + (
                f"<table><thead><tr><th>Month</th><th>Photos</th><th>Videos</th></tr></thead><tbody>{months}</tbody></table>"
                if months
                else "<p>No photos yet.</p>"
            )
            + (f"<h2>Newest</h2><ul>{latest}</ul>{more}" if latest else "")
        )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Photo timeline</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('photos')}<h1>Photo timeline</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def _paging(report: dict[str, Any]) -> str:
    """PHO-01: links to the older and newer pages of the timeline, each by the Core's own cursor (never built from the owner's input)."""
    links = []
    if report.get("next_cursor"):
        links.append(f"<a href='/photos/timeline?cursor={quote_plus(report['next_cursor'])}'>Older photos</a>")
    if report.get("previous_cursor"):
        links.append(f"<a href='/photos/timeline?cursor={quote_plus(report['previous_cursor'])}'>Newer photos</a>")
    return f"<p>{' · '.join(links)}</p>" if links else ""


CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,3}):[a-f0-9]{64}")  # the Core's own cursor form; anything else is not sent


def timeline_report(fetch: Fetch | None, cursor: str = "") -> dict[str, Any] | None:
    """Ask the Core for the owner's photo timeline (one page when a valid cursor is given); None when there is no connection or the Core refuses."""
    if fetch is None:
        return None
    path = PATH + (f"?cursor={cursor}" if cursor and CURSOR.fullmatch(cursor) else "")
    reply = fetch(path)
    if not isinstance(reply, dict) or "state" not in reply:
        return None
    return reply
