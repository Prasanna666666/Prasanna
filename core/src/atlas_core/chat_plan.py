"""The chat's lookup plan: the model chooses which permitted sources to search and a query for each; this module checks it before any source is read. An accepted plan may narrow the sources, never widen them.

The plan is a JSON object {"lookups": [{"source": "documents", "query": "boiler repair cost"}, ...]}. It is accepted only if every source is
one the owner permits, each source appears once, the count is within the specialists' limit, and each query is short plain text. A plan
that fails any check is rejected whole and every permitted source is read with the owner's own question instead. Nothing here reads a
source or calls a model; the caller decides what to do with the accepted queries."""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from dataclasses import dataclass

MAX_LOOKUPS = 4  # one per source at most; the same limit the specialists use
MAX_QUERY_CHARS = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Plan:
    queries: dict[str, str]  # the sources to search -> the query to read each with (an accepted plan lists only the sources it chose)
    proposed: bool  # True when the model's plan was accepted; False when every permitted source is searched with the owner's question
    reason: str  # "accepted", or the code of the first check that failed
    skipped: tuple[str, ...] = ()  # permitted sources the accepted plan left out: not searched, and reported as such


def _json_object(text: str) -> dict | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _entries(lookups: list, permitted: Collection[str]) -> tuple[dict[str, str] | None, str]:
    """The sources and queries of a plan's lookups, or the reason the first failing check rejects it."""
    if not lookups or len(lookups) > MAX_LOOKUPS:
        return None, "bad_count"
    queries: dict[str, str] = {}
    for item in lookups:
        if not isinstance(item, dict) or set(item) != {"source", "query"}:
            return None, "bad_entry"
        source, query = item["source"], item["query"]
        if not isinstance(source, str) or source not in permitted:
            return None, "source_not_permitted" if isinstance(source, str) else "bad_entry"
        if source in queries:
            return None, "duplicate_source"
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS or _CONTROL.search(query):
            return None, "bad_query"
        queries[source] = query.strip()
    return queries, "accepted"


def validate(text: str, permitted: Collection[str], question: str) -> Plan:
    """Check the model's plan text. Returns a Plan that covers every permitted source."""
    fallback = dict.fromkeys(permitted, question)
    raw = _json_object(text)
    if raw is None or not isinstance(raw.get("lookups"), list):
        return Plan(fallback, False, "not_a_plan")
    queries, reason = _entries(raw["lookups"], permitted)
    if queries is None:
        return Plan(fallback, False, reason)
    skipped = tuple(sorted(set(permitted) - set(queries)))
    return Plan(queries, True, "accepted", skipped)
