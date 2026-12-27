"""One search across every source the owner has allowed: documents and mail (their text passages, with exact spans) and photos (matched on
every detail the file holds, and filtered by capture time, size and place). Each result names its source; each source reports whether it
was searched, how many items it holds, and whether its index is complete, so a partial index is never shown as complete.

A filter (time, size, place) is applied only by a source that can apply it. A source that cannot is not searched for that query and is
reported as skipped, so a filtered search never returns unfiltered results from another source.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from .photo_index import PhotoIndex

RESULT_LIMIT = 100
FILTER_KEYS = frozenset({"kind", "since", "until", "min_bytes", "max_bytes", "near"})


def terms(query: str) -> list[str]:
    """Split a query into its non-empty words."""
    return [word for word in query.split() if word]


def _search_source(
    access: Any,
    source_type: str,
    index: Any,
    query: str,
    words: Any,
    filters: Mapping[str, Any],
    bound: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """Search one source (or record why not). Returns its coverage entry and its hits when it was searched."""
    if not access.permitted(source_type):
        return {"source_type": source_type, "searched": False, "reason": "not_permitted", "total": 0, "complete": False}, None
    stats = index.coverage()
    if filters and not isinstance(index, PhotoIndex):
        bound[source_type] = _grant(access, source_type)
        entry = {"source_type": source_type, "searched": False, "reason": "filter_not_supported", "total": stats["total"], "complete": bool(stats["complete"])}
        return entry, None
    bound[source_type] = _grant(access, source_type)
    hits = _photo_hits(index, words, filters) if isinstance(index, PhotoIndex) else _text_hits(index, source_type, query, words)
    entry = {
        "source_type": source_type,
        "searched": True,
        "reason": None,
        "total": stats["total"],
        "matched": len(hits),
        "complete": bool(stats["complete"]),
    }
    return entry, hits


def unified_search(
    query: str, *, indexes: Mapping[str, Any], access: Any, filters: Mapping[str, Any] | None = None, limit: int = RESULT_LIMIT
) -> dict[str, Any]:
    """Search every permitted source. Results are ranked by how many query words they contain, then by time, newest first.

    Every source that contributes data to the answer (its results, or its counts in coverage) is bound to the grant it was read under. After the last
    read, all bound grants are checked in one atomic call; a source whose grant is gone or changed contributes no results and its counts are cleared.
    """
    words = terms(query)
    filters = {k: v for k, v in dict(filters or {}).items() if v is not None}
    if not words and not filters:
        return {"state": "empty_query", "results": [], "coverage": []}
    bound: dict[str, Any] = {}
    gathered: dict[str, list[dict[str, Any]]] = {}
    coverage: list[dict[str, Any]] = []
    for source_type in sorted(indexes):
        entry, hits = _search_source(access, source_type, indexes[source_type], query, words, filters, bound)
        coverage.append(entry)
        if hits is not None:
            gathered[source_type] = hits
    still = _still_granted(access, bound)  # the last check, atomic over every bound grant; then again at delivery by the route
    results = [hit for source_type in sorted(still & set(gathered)) for hit in gathered[source_type]]
    for entry in coverage:
        if entry["source_type"] not in still and (entry["searched"] or entry["total"]):
            entry.update(searched=False, reason="not_permitted", total=0, matched=0, complete=False)
    results.sort(key=lambda hit: (-hit["score"], -_time_key(hit), hit["source_id"]))
    return {"state": "ok", "results": results[:limit], "coverage": coverage}


def _still_granted(access: Any, bound: Mapping[str, Any]) -> set[str]:
    """The sources whose bound grant is still in force, decided together: one atomic check when the access object has one."""
    retain = getattr(access, "retain_granted", None)
    if callable(retain):
        checked = {source: grant for source, grant in bound.items() if grant is not None}
        retained = set(retain(checked)) if checked else set()
        return {source for source in bound if source in retained or (bound[source] is None and access.permitted(source))}
    return {source for source in bound if access.permitted(source) and _grant(access, source) == bound[source]}


def _grant(access: Any, source_type: str) -> Any:
    """The grant the source was searched under, when the access object names one (the same grant must still be in force at the end)."""
    grant_id = getattr(access, "grant_id", None)
    return grant_id(source_type) if callable(grant_id) else None


def _time_key(hit: dict[str, Any]) -> float:
    when = hit.get("when")
    if not when:
        return 0.0
    try:
        return datetime.fromisoformat(when).timestamp()
    except ValueError:
        return 0.0


def _photo_hits(index: PhotoIndex, words: list[str], filters: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = index.find(
        kind=filters.get("kind"),
        since=filters.get("since"),
        until=filters.get("until"),
        min_bytes=filters.get("min_bytes"),
        max_bytes=filters.get("max_bytes"),
        near=tuple(filters["near"]) if filters.get("near") else None,
        words=words,
    )
    return [
        {
            "source_type": index.source_type,
            "source_id": row["source_id"],
            "title": row["file_name"],
            "when": row["taken"],
            "score": len(words),
            "detail": {
                "kind": row["kind"],
                "size_bytes": row["size_bytes"],
                "date_source": row["date_source"],
                "latitude": row["latitude"],
                "longitude": row["longitude"],
            },
        }
        for row in rows
    ]


def _text_hits(index: Any, source_type: str, query: str, words: list[str]) -> list[dict[str, Any]]:
    if not words or not hasattr(index, "search"):
        return []
    hits = []
    for passage in index.search(source_type, query):
        evidence = passage["evidence"]
        text = passage["text"]
        lowered = text.lower()
        score = sum(1 for word in words if word.lower() in lowered)
        hits.append(
            {
                "source_type": source_type,
                "source_id": evidence["source_id"],
                "title": None,
                "when": None,
                "score": score,
                "text": text,
                "evidence": evidence,
            }
        )
    return hits
