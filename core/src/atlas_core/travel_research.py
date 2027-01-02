"""One read-only owner-selected travel research pass over approved exact public pages."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from .errors import CoreError

MAX_SOURCES = 5
MAX_BUDGET = 12_000
MAX_EXCERPT = 2_000
CATEGORIES = ("route", "lodging", "entry_rules", "vegetarian", "accessibility")


def current(check: Callable[[], bool]) -> None:
    """Raise a forbidden error when the check says the owner is no longer current."""
    if not check():
        raise CoreError("forbidden")


def _url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and url.netloc == url.hostname and bool(url.path) and not url.query and not url.fragment
    except ValueError:
        return False


def _check_selection(selected: list[dict[str, Any]]) -> None:
    if not 1 <= len(selected) <= MAX_SOURCES or len({(row["category"], row["url"]) for row in selected}) != len(selected):
        raise CoreError("invalid_request")
    if any(row["category"] not in CATEGORIES or not _url(row["url"]) for row in selected):
        raise CoreError("invalid_request")


def _read_item(number: int, row: dict[str, Any], read: Callable[[str], dict[str, Any]], cache: dict[str, Any], check: Callable[[], bool]) -> dict[str, Any]:
    """One selected source as a row: read, not_usable, or unavailable."""
    current(check)
    url = row["url"]
    item = {"id": str(number), "category": row["category"], "url": url, "state": "unavailable"}
    try:
        if url not in cache:
            cache[url] = read(url)
        result = cache[url]
    except CoreError:
        current(check)
        return item
    current(check)
    evidence = str(result.get("text", ""))
    bound = result.get("url") == url  # the excerpt must come from the exact approved address, not a redirect target
    if not bound or result.get("injection_flags") or not evidence.strip() or result.get("trust") != "untrusted" or result.get("authority") != "none":
        return item | {"state": "not_usable"}
    # All details originate in the permitted public reader; no generated passage or inferred update date.
    excerpt = evidence[:MAX_EXCERPT]
    item |= {
        "state": "read",
        "url": result["url"],
        "retrieved_at": result["retrieved_at"],
        "content_hash": result["content_hash"],
        "excerpt": excerpt,
        "partial": bool(result.get("truncated")) or len(excerpt) < len(evidence),
    }
    if "published_at" in result:
        item["published_at"] = result["published_at"]
    return item


def read_sources(body: dict[str, Any], read: Callable[[str], dict[str, Any]], check: Callable[[], bool]) -> list[dict[str, Any]]:
    """Read the selected sources through the reader, after checking the owner is current, and return the rows."""
    selected = body["sources"]
    _check_selection(selected)
    cache: dict[str, Any] = {}
    return [_read_item(number, row, read, cache, check) for number, row in enumerate(selected, 1)]


def _model_quotes(quotes: Callable[..., dict[str, Any]], text: str, digest: str, check: Callable[[], bool]) -> tuple[dict[str, Any] | None, str | None]:
    """The model's reply, or (None, status) when the model call fails."""
    try:
        reply = quotes(
            text,
            digest,
            "Compare the selected travel sources. Quote exactly the route, lodging, entry rules, vegetarian, accessibility, price or refund terms; omit absent evidence.",
            check,
        )
    except CoreError as exc:
        current(check)
        return None, "model_unavailable" if exc.code == "model_unavailable" else "not_verified"
    current(check)
    return reply, None


def _verified_extracts(reply: dict[str, Any], digest: str, sources: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Quotes the model gave that appear exactly once in one source, when the reply is bound to this text."""
    extracts: list[dict[str, str]] = []
    if reply.get("status") == "verified_quotes" and reply.get("original_sha256") == digest:
        for quote in dict.fromkeys(reply.get("quotes", [])):
            if not isinstance(quote, str) or not quote.strip():
                continue
            matches = [row for row in sources if quote in row["excerpt"]]
            if len(matches) == 1:
                extracts.append({"id": matches[0]["id"], "quote": quote})
    return extracts


def prepare(
    body: dict[str, Any], read: Callable[[str], dict[str, Any]], quotes: Callable[..., dict[str, Any]] | None, check: Callable[[], bool]
) -> dict[str, Any]:
    """Prepare a travel research request by reading its sources and building the research text."""
    results = read_sources(body, read, check)
    sources = [row for row in results if row["state"] == "read"]
    text = "\n\n".join(f"{row['category']}\n{row['excerpt']}" for row in sources)
    current(check)
    status = "no_evidence" if not sources else "model_unavailable" if quotes is None else "not_verified"
    extracts: list[dict[str, str]] = []
    if sources and quotes is not None and len(text.encode("utf-8")) <= MAX_BUDGET:
        digest = hashlib.sha256(text.encode()).hexdigest()
        reply, failure = _model_quotes(quotes, text, digest, check)
        if failure is not None:
            status = failure
        else:
            extracts = _verified_extracts(reply or {}, digest, sources)
            if extracts:
                status = "verified_quotes"
    current(check)
    return {"status": status, "sources": results, "extracts": extracts}
