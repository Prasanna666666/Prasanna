"""Document search through the Core's library route (API 1.1, POST /v1/library/search, scope "documents").

The Core answers only for documents the launcher gave it (`--documents-source documents=FOLDER`). The page shows what the Core
says, including coverage: a search that has not read every document is labelled as partial, never as complete. Nothing is
rendered unless the Core answered; `None` means the caller should fall back to the local search of the same folder.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

LIBRARY_PATH = "/v1/library/search"
SCOPE = ["documents"]
STATES = {
    "results": "Matching passages from your documents.",
    "no_results": "No matches in your documents.",
    "partial": "Some documents are not searched yet, so there may be more matches.",
    "partial_no_results": "No matches yet, but some documents are not searched yet.",
    "denied": "The Core did not allow this search.",
}


def search(post: Callable[[str, dict[str, Any]], dict[str, Any] | None], query: str) -> dict[str, Any] | None:
    """The Core's answer for the query, or None if the Core did not answer or returned something not understood."""
    reply = post(LIBRARY_PATH, {"query": query, "scope": SCOPE})
    if not isinstance(reply, dict) or reply.get("state") not in STATES or reply.get("state") == "denied":
        return None  # a denied search (no owner grant yet) is not an answer: the caller searches the folder itself
    return reply


def render(query: str, reply: dict[str, Any]) -> str:
    """HTML for a Core answer: its state, its passages with their source, and its coverage."""
    state = reply["state"]
    items = "".join(
        f"<li><strong>{html.escape(str(r.get('title', '')))}</strong> ({html.escape(str(r.get('locator_kind', '')))})<br>"
        f"{html.escape(str(r.get('excerpt', '')))}</li>"
        for r in reply.get("results", [])
    )
    coverage = "".join(
        f"<li>{html.escape(str(c.get('source_type', '')))}: {int(c.get('searched', 0))} of {int(c.get('total', 0))} read"
        f"{'' if c.get('complete') else ' (not complete)'}</li>"
        for c in reply.get("coverage", [])
    )
    return (
        f"<h2>Results for “{html.escape(query)}”</h2><p role='status'>{html.escape(STATES[state])}</p>"
        + (f"<ul>{items}</ul>" if items else "")
        + (f"<h3>Coverage</h3><ul>{coverage}</ul>" if coverage else "")
    )
