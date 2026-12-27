"""One owner-selected news briefing: source-bounded local evidence, never generated claims or automatic publication."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from .errors import CoreError
from .news_file import MAX_BYTES, MAX_CONFLICTS, MAX_DISPLAY, MAX_VARIANTS

MAX_SOURCES = 3
MAX_CANDIDATES = 12
MAX_QUOTES = 8
MAX_MODEL_BYTES = 12_000
QuotePort = Callable[[str, str, str, Callable[[], bool]], dict[str, Any]]
FeedPort = Callable[[str], dict[str, Any]]


def _current(current: Callable[[], bool]) -> None:
    if not current():
        raise CoreError("forbidden")


def _collect(body: dict[str, Any], local: FeedPort, public: FeedPort, current: Callable[[], bool]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    feeds, urls = body["feeds"], body["urls"]
    if not 1 <= len(feeds) + len(urls) <= MAX_SOURCES or sum(len(feed.encode("utf-8")) for feed in feeds) > MAX_BYTES:
        raise CoreError("invalid_request")
    results, reports = [], []
    for kind, reader, values in (("file", local, feeds), ("public", public, urls)):
        for number, value in enumerate(values, 1):
            _current(current)
            ident = {"kind": kind, "number": number}
            try:
                result = reader(value)
                results.append(result)
                reports.append(
                    ident | {"state": "read", "entries": result["entry_count"], "returned": len(result["headlines"]), "omitted": result.get("omitted", 0)}
                )
            except CoreError:
                _current(current)  # a changed grant withholds the entire result, not a stale partial answer
                reports.append(ident | {"state": "unavailable"})  # no private URL, raw XML or provider body is echoed
    _current(current)
    return results, reports


def _merge(results: list[dict[str, Any]], now: datetime, days: int) -> tuple[list[dict[str, Any]], dict[str, int], list[dict[str, Any]]]:
    variants: dict[str, list[dict[str, Any]]] = {}
    known_disputed: set[str] = set()
    returned_ids: set[str] = set()
    omitted_variants: dict[str, int] = {}
    omitted = rows_count = entries = conflicts_unknown = 0
    for result in results:
        entries += result["entry_count"]
        omitted += result.get("omitted", 0)
        conflicts_unknown += result.get("conflicts_omitted", 0)
        for row in result["headlines"]:
            rows_count += 1
            returned_ids.add(row["id"])
            found = variants.setdefault(row["id"], [])
            if row not in found:
                found.append(row)
        # Conflicts within a feed are never model evidence, even when one variant falls outside this view's date range.
        for conflict in result.get("conflicts", []):
            key = conflict["id"]
            known_disputed.add(key)
            omitted_variants[key] = omitted_variants.get(key, 0) + conflict["omitted_variants"]
            found = variants.setdefault(key, [])
            for row in conflict["variants"]:
                if row not in found:
                    found.append(row)
    disputed = [key for key, items in variants.items() if key in known_disputed or len(items) > 1]
    conflict_rows = [
        {"id": key, "variants": variants[key][:MAX_VARIANTS], "omitted_variants": omitted_variants.get(key, 0) + max(0, len(variants[key]) - MAX_VARIANTS)}
        for key in disputed[:MAX_CONFLICTS]
    ]
    clean = [items[0] for key, items in variants.items() if key not in disputed]
    in_date = [row for row in clean if datetime.fromisoformat(row["published"]) >= now - timedelta(days=days)]
    coverage = {
        "entries": entries,
        "omitted": omitted,
        "outside_date": len(clean) - len(in_date),
        "duplicate_occurrences": rows_count - len(returned_ids),
        "conflicts": len(disputed),
        "conflicts_omitted": max(0, len(disputed) - MAX_CONFLICTS) + conflicts_unknown,
    }
    # A parser cap may hide some disputed source IDs. Without those IDs, do not claim clean global dedup for overlapping feeds.
    return in_date, coverage, conflict_rows


def _rank(rows: list[dict[str, Any]], interest: str) -> list[dict[str, Any]]:
    terms = set(re.findall(r"\w+", interest.casefold()))
    if not terms:
        raise CoreError("invalid_request")

    def key(row: dict[str, Any]) -> tuple[int, str, str]:
        contents = set(re.findall(r"\w+", f"{row['title']} {row.get('publisher_excerpt', '')}".casefold()))
        return len(terms & contents), row["published"], row["id"]

    # Explicit, deterministic whole-word focus. No claim that this is semantic search or that omitted stories are irrelevant.
    return sorted((row for row in rows if key(row)[0]), key=key, reverse=True)


def _request_quotes(quotes: QuotePort, text: str, digest: str, question: str, current: Callable[[], bool]) -> tuple[str | None, Any]:
    """The model's reply, or the failure status when the model could not answer."""
    _current(current)
    try:
        reply = quotes(text, digest, question, current)
    except CoreError as exc:
        _current(current)
        return ("model_unavailable" if exc.code == "model_unavailable" else "not_verified"), None
    _current(current)
    return None, reply


def _unique_extracts(reply: dict[str, Any], candidates: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Quotes that name exactly one candidate, in the order the model gave them."""
    extracts = []
    for quote in dict.fromkeys(reply.get("quotes", [])):
        if not isinstance(quote, str) or not quote.strip():
            continue
        matches = [row for row in candidates if quote in row["title"] or quote in row.get("publisher_excerpt", "")]
        if len(matches) == 1:
            extracts.append({"id": matches[0]["id"], "quote": quote})
    return extracts


def _extract(candidates: list[dict[str, Any]], interest: str, quotes: QuotePort | None, current: Callable[[], bool]) -> tuple[str, list[dict[str, str]]]:
    """The existing runtime verifies exact citations; only uniquely attributable title/excerpt extracts leave this module."""
    if not candidates:
        return "no_evidence", []
    if quotes is None:
        return "model_unavailable", []
    pieces = [f"{row['title']}\n{row.get('publisher_excerpt', '')}" for row in candidates]
    text = "\n\n".join(pieces)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if len(text.encode("utf-8")) > MAX_MODEL_BYTES:
        return "not_verified", []
    question = f"Select exact source quotes relevant to this news interest: {interest}. Use only the selected evidence; no unsupported claims."
    failure, reply = _request_quotes(quotes, text, digest, question, current)
    if failure is not None:
        return failure, []
    if reply.get("status") != "verified_quotes" or reply.get("original_sha256") != digest:
        return "not_verified", []
    extracts = _unique_extracts(reply, candidates)
    return ("verified_quotes", extracts[:MAX_QUOTES]) if extracts else ("not_verified", [])


def prepare(
    body: dict[str, Any],
    now: datetime,
    local: FeedPort,
    public: FeedPort,
    quotes: QuotePort | None,
    current: Callable[[], bool],
) -> dict[str, Any]:
    """No stores, tools or owner context: just the deliberately selected feed snapshots and local model."""
    interest = body["interest"].strip()
    if not interest or not interest.isprintable():
        raise CoreError("invalid_request")
    results, reports = _collect(body, local, public, current)
    rows, coverage, disputes = _merge(results, now, body["days"])
    ranked = _rank(rows, interest)
    visible = ranked[:MAX_DISPLAY]
    candidates = []
    size = 0
    for row in visible[:MAX_CANDIDATES] if not coverage["conflicts_omitted"] else []:
        # Stop rather than silently cut a source passage; the candidate coverage count is returned below.
        piece_size = len(f"{row['title']}\n{row.get('publisher_excerpt', '')}\n\n".encode())
        if size + piece_size > MAX_MODEL_BYTES:
            break
        candidates.append(row)
        size += piece_size
    status, extracts = _extract(candidates, interest, quotes, current)
    if coverage["conflicts_omitted"] and visible:
        status = "not_verified"  # incomplete conflict IDs mean we cannot qualify a model selection
    _current(current)
    return {
        "as_of": now.isoformat(),
        "interest": interest,
        "days": body["days"],
        "status": status,
        "requested": len(body["feeds"]) + len(body["urls"]),
        "read": len(results),
        "coverage": coverage | {"outside_display": len(ranked) - len(visible), "outside_interest": len(rows) - len(ranked)},
        "source_reports": reports,
        "conflict_evidence": disputes,
        "headlines": visible,
        "model_candidates": len(candidates) if status not in {"model_unavailable", "no_evidence"} else 0,
        "extracts": extracts,
    }
