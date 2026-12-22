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
    return [word for word in query.split() if word]


def unified_search(
    query: str, *, indexes: Mapping[str, Any], access: Any, filters: Mapping[str, Any] | None = None, limit: int = RESULT_LIMIT
) -> dict[str, Any]:
    """Search every permitted source. Results are ranked by how many query words they contain, then by time, newest first."""
    words = terms(query)
    filters = {k: v for k, v in dict(filters or {}).items() if v is not None}
    if not words and not filters:
        return {"state": "empty_query", "results": [], "coverage": []}
    results: list[dict[str, Any]] = []
    coverage: list[dict[str, Any]] = []
    for source_type in sorted(indexes):
        index = indexes[source_type]
        if not access.permitted(source_type):
            coverage.append({"source_type": source_type, "searched": False, "reason": "not_permitted", "total": 0, "complete": False})
            continue
        stats = index.coverage()
        if filters and not isinstance(index, PhotoIndex):
            coverage.append(
                {"source_type": source_type, "searched": False, "reason": "filter_not_supported", "total": stats["total"], "complete": bool(stats["complete"])}
            )
            continue
        hits = _photo_hits(index, words, filters) if isinstance(index, PhotoIndex) else _text_hits(index, source_type, query, words)
        results.extend(hits)
        coverage.append(
            {
                "source_type": source_type,
                "searched": True,
                "reason": None,
                "total": stats["total"],
                "matched": len(hits),
                "complete": bool(stats["complete"]),
            }
        )
    results.sort(key=lambda hit: (-hit["score"], -_time_key(hit), hit["source_id"]))
    return {"state": "ok", "results": results[:limit], "coverage": coverage}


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
