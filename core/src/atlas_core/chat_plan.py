"""The chat's lookup plan: the model proposes one query per permitted source, and this module checks it before any source is read.

The plan is a JSON object {"lookups": [{"source": "documents", "query": "boiler repair cost"}, ...]}. It is accepted only if every source is
one the owner permits, each source appears once, the count is within the specialists' limit, and each query is short plain text. A plan
that fails any check is rejected whole and every permitted source is read with the owner's own question instead. Nothing here reads a
source or calls a model; the caller decides what to do with the accepted queries.

A tool request is the same idea for on-demand lookups (PRD-Q05, CHAT-01): {"requests": [{"tool": "mail_search", "words": ["boiler"]}]},
naming only read-only tools of the approved catalogue that the caller offered for this question. The model is given the question and that
catalogue, never any retrieved content, and a request that fails any check is rejected whole."""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date

MAX_LOOKUPS = 4  # one per source at most; the same limit the specialists use
MAX_QUERY_CHARS = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_WORDS = 6
_WORD = re.compile(r"[^\W_][\w'.@-]{0,39}")  # one plain word: no space, quote, colon or leading minus, so no search operator
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_OPERATORS = frozenset({"and", "or", "not"})
# The approved catalogue: every tool is read-only. name -> (description, optional arguments besides "words")
TOOLS: dict[str, tuple[str, tuple[str, ...]]] = {
    "mail_search": ("search the owner's connected Gmail", ("sender", "since", "until")),
    "document_lookup": ("read the owner's documents folder", ()),
}


@dataclass(frozen=True)
class ToolRequest:
    tool: str
    words: tuple[str, ...]
    sender: str | None = None
    since: str | None = None  # ISO date, inclusive
    until: str | None = None  # ISO date, inclusive


@dataclass(frozen=True)
class Plan:
    queries: dict[str, str]  # every permitted source -> the query to read it with
    proposed: bool  # True when the model's plan was accepted; False when every source uses the owner's question
    reason: str  # "accepted", or the code of the first check that failed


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
    return Plan({source: queries.get(source, question) for source in permitted}, True, "accepted")


def catalogue(offered: Collection[str]) -> str:
    """The instructions for the model: the offered tools and the one reply shape."""
    rows = []
    for name, (text, optional) in TOOLS.items():
        if name in offered:
            extra = f"; optional: {', '.join(optional)} (dates as YYYY-MM-DD)" if optional else ""
            rows.append(f"- {name}: {text}; arguments: words (1 to {MAX_WORDS} single search words){extra}")
    shape = '{"requests": [{"tool": "<name>", "words": ["<word>"]}]}'
    return "\n".join(["Choose read-only lookups for the question. Reply with one JSON object only, each tool at most once:", shape, *rows])


def _word(value: object) -> str | None:
    if not isinstance(value, str) or not _WORD.fullmatch(value) or value.casefold() in _OPERATORS:
        return None
    return value.casefold()


def _day(value: object) -> str | None:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _request(item: object, offered: Collection[str]) -> ToolRequest | None:
    if not isinstance(item, dict):
        return None
    tool, words = item.get("tool"), item.get("words")
    if not isinstance(tool, str) or tool not in TOOLS or tool not in offered:
        return None
    optional = set(item) - {"tool", "words"}
    if not optional <= set(TOOLS[tool][1]) or not isinstance(words, list) or not 1 <= len(words) <= MAX_WORDS:
        return None
    checked = [_word(word) for word in words]
    extra = {name: (_word if name == "sender" else _day)(item[name]) for name in optional}
    if None in checked or None in extra.values():
        return None
    return ToolRequest(tool, tuple(dict.fromkeys(w for w in checked if w)), **extra)


def validate_requests(text: str, offered: Collection[str]) -> tuple[ToolRequest, ...]:
    """The model's tool requests, or () when the reply is not exactly a valid request for offered tools (the fixed rules then answer)."""
    try:
        data = json.loads(text.strip())
    except (ValueError, RecursionError):
        return ()
    if not isinstance(data, dict) or set(data) != {"requests"} or not isinstance(data["requests"], list):
        return ()
    if not 1 <= len(data["requests"]) <= len(TOOLS):
        return ()
    found = [_request(item, offered) for item in data["requests"]]
    accepted = tuple(request for request in found if request is not None)
    if len(accepted) != len(found) or len({request.tool for request in accepted}) != len(accepted):
        return ()
    return accepted
