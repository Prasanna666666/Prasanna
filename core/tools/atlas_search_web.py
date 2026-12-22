"""The home search box's answer: the Core's fetch across every permitted source (documents, mail text, photos), each result with
its source, and the coverage of each source. The model is not needed for this answer. Everything shown is escaped."""

from __future__ import annotations

import html
from typing import Any

SOURCE_LABELS = {"documents": "Document", "mail": "Mail", "mail_attachment": "Mail attachment", "photos": "Photo", "finance": "Finance", "health": "Health"}


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _result(hit: dict[str, Any]) -> str:
    label = SOURCE_LABELS.get(hit.get("source_type", ""), hit.get("source_type", ""))
    when = f" <small>{_e(hit['when'])}</small>" if hit.get("when") else ""
    text = f"<p>{_e(hit['text'])}</p>" if hit.get("text") else ""
    detail = hit.get("detail") or {}
    facts = ""
    if hit.get("source_type") == "photos" and detail.get("size_bytes") is not None:
        facts = f"<small>{_e(detail['size_bytes'])} bytes</small>"
    return f"<li><span class='pill'>{_e(label)}</span> <strong>{_e(hit.get('title') or '')}</strong>{when}{text}{facts}</li>"


def _coverage(entries: list[dict[str, Any]]) -> str:
    rows = []
    for entry in entries:
        label = SOURCE_LABELS.get(entry["source_type"], entry["source_type"])
        if entry.get("searched"):
            status = "searched, complete" if entry.get("complete") else "searched, index not complete"
        elif entry.get("reason") == "filter_not_supported":
            status = "not searched: this source cannot apply the filter"
        else:
            status = "not searched: no permission"
        rows.append(f"<tr><td>{_e(label)}</td><td>{_e(status)}</td><td>{_e(entry.get('total', 0))} items</td></tr>")
    if not rows:
        return ""
    return "<h2>Sources</h2><table><thead><tr><th>Source</th><th>Status</th><th>Items</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>"


def results_html(text: str, reply: dict[str, Any]) -> str:
    """The results block for the home page: a withheld answer shows no results; an ok answer lists them with each source's coverage."""
    if reply.get("state") == "withheld":
        return "<p role='alert'>A source changed permission during the search, so no results are shown.</p>"
    results = reply.get("results", [])
    count = f"{len(results)} result{'s' if len(results) != 1 else ''} for “{_e(text)}”"
    items = "<ul class='results'>" + "".join(_result(hit) for hit in results) + "</ul>"
    return f"<p role='status'>{count}</p>{items}{_coverage(reply.get('coverage', []))}"
