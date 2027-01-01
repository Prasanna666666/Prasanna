"""The chat's lookup plan: the model proposes one query per permitted source, and this module checks it before any source is read.

The plan is a JSON object {"lookups": [{"source": "documents", "query": "boiler repair cost"}, ...]}. It is accepted only if every source is
one the owner permits, the count is within MAX_LOOKUPS, and each query is short plain text. A question about several things has one lookup for
each: the lookups of one source are kept together, parted by BETWEEN. A plan
that fails any check is rejected whole and nothing is read. A plan with no lookup means that the message needs no record. Nothing here reads a
source or calls a model; the caller decides what to do with the accepted queries.

The Core's zero-literal planner (service._plan) and the Home route's live mail and on-demand documents (PRD-Q05, CHAT-01) both use this one
check, and both give the model the same instructions (mlx_runtime.PLAN_INSTRUCTIONS)."""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Any

from .understanding import ACTIONS

MAX_LOOKUPS = 12  # a question about several things takes several lookups; each is a few milliseconds in the saved index
BETWEEN = " | "  # stands between the lookups of one source
MAX_QUERY_CHARS = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_WORDS = 6
MAX_REPLY_CHARS = 600
MAX_KEPT, MAX_TOPIC_CHARS = 5, 60
OWN_WORDS = 0.7  # the share of a kept fact that must be the owner's own words; the rest is grammar ("my" for "I")
_WORD = re.compile(r"[^\W_]+")  # plain word tokens only: no operator, quote or colon can survive search_words
_OPERATORS = frozenset({"and", "or", "not"})


@dataclass(frozen=True)
class ToolRequest:
    """A request from the model to call one tool with its words."""

    tool: str
    words: tuple[str, ...]
    sender: str | None = None
    since: str | None = None  # ISO date, inclusive
    until: str | None = None  # ISO date, inclusive


@dataclass(frozen=True)
class Plan:
    """The plan for a chat turn: the query for each permitted source and whether the model plan was accepted."""

    queries: dict[str, str]  # each source the model chose -> the query to read it with
    proposed: bool  # True when the model's plan was accepted
    reason: str  # "accepted", or the code of the first check that failed
    named: tuple[str, ...] = ()  # the sources the model chose, in its order
    remember: tuple[tuple[str, str], ...] = ()  # (fact, topic) the owner asked Atlas to keep, in the owner's own words
    errand: bool = False  # the owner asks Atlas to carry something out, not only to answer: the steps are then planned and checked as an errand
    team: bool = False  # the model says the answer must combine several sources: each specialist then works out its own part first
    reply: str = ""  # the model's own short answer to a message that one short answer can settle without any record
    ledger: dict[str, Any] | None = None  # which ledger entries the question is about (entries.select), and whether it asks for all of them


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
    if len(lookups) > MAX_LOOKUPS:
        return None, "bad_count"
    queries: dict[str, str] = {}
    for item in lookups:
        if not isinstance(item, dict) or set(item) != {"source", "query"}:
            return None, "bad_entry"
        source, query = item["source"], item["query"]
        if not isinstance(source, str) or source not in permitted:
            return None, "source_not_permitted" if isinstance(source, str) else "bad_entry"
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS or _CONTROL.search(query):
            return None, "bad_query"
        words = " ".join(query.replace("|", " ").split())
        queries[source] = words if source not in queries else BETWEEN.join(dict.fromkeys((*queries[source].split(BETWEEN), words)))
    return queries, "accepted"


def _asked_to_keep(raw: dict, question: str) -> tuple[tuple[str, str], ...]:
    """The facts the owner asked Atlas to remember. The planner saw only the owner's message, and each fact must be made of that message's own words, so
    neither a document nor the model can put a fact into the owner's memory."""
    rows, said = raw.get("remember"), {word.casefold() for word in _WORD.findall(question)}
    kept: list[tuple[str, str]] = []
    for row in rows[:MAX_KEPT] if isinstance(rows, list) else []:
        fact, topic = (row.get("text"), row.get("topic")) if isinstance(row, dict) else (None, None)
        if not isinstance(fact, str) or not 0 < len(fact.strip()) <= MAX_QUERY_CHARS or _CONTROL.search(fact):
            continue
        words = [word.casefold() for word in _WORD.findall(fact)]
        own = [word in said for word in words]
        if not words or sum(own) < OWN_WORDS * len(words) or any(not mine and any(c.isdigit() for c in word) for word, mine in zip(words, own, strict=True)):
            continue
        plain = isinstance(topic, str) and 0 < len(topic.strip()) <= MAX_TOPIC_CHARS and not _CONTROL.search(topic) and "|" not in topic
        kept.append((fact.strip(), str(topic).strip() if plain else ""))
    return tuple(kept)


def _short_reply(raw: dict) -> str:
    said = raw.get("reply")
    return said.strip() if isinstance(said, str) and len(said) <= MAX_REPLY_CHARS and not _CONTROL.search(said) else ""


def _day(value: object) -> str | None:
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def _ledger(raw: dict) -> dict[str, Any] | None:
    """The model's choice of ledger entries, in closed form: known kinds, real days and two switches."""
    asked = raw.get("ledger")
    if not isinstance(asked, dict) or not isinstance(asked.get("kinds"), list):
        return None
    kinds = [kind for kind in ACTIONS if kind in asked["kinds"]]
    if not kinds:
        return None
    unpaid, everything = asked.get("unpaid") is True, asked.get("all") is True
    return {"kinds": kinds, "from": _day(asked.get("from")), "to": _day(asked.get("to")), "unpaid": unpaid, "all": everything}


def validate(text: str, permitted: Collection[str], question: str) -> Plan:
    """Validate the model's source selection. Empty lookups means no personal-data retrieval.

    Invalid plans fail closed; they never expand into a search of every permitted source.
    """
    raw = _json_object(text)
    if raw is not None and "lookups" not in raw and (_short_reply(raw) or _ledger(raw)):
        raw = {**raw, "lookups": []}  # the model answered directly and left the empty list out: it chose no source
    if raw is None or not isinstance(raw.get("lookups"), list):
        return Plan({}, False, "not_a_plan")
    kept = _asked_to_keep(raw, question)
    queries, reason = _entries(raw["lookups"], permitted)
    if queries is None:
        return Plan({}, False, reason, remember=kept, errand=raw.get("do") is True)
    return Plan(
        queries,
        True,
        "accepted",
        tuple(queries),
        kept,
        raw.get("do") is True,
        raw.get("team") is True and len(queries) > 1,
        _short_reply(raw) if not queries and raw.get("do") is not True and not kept and _ledger(raw) is None else "",
        _ledger(raw),
    )


def search_words(query: str) -> tuple[str, ...]:
    """The plain words of one planned query, each once, at most MAX_WORDS: no operator, quote or colon, so nothing sent to a provider can widen the search."""
    found = [w.casefold() for w in _WORD.findall(query) if len(w) >= 2 and w.casefold() not in _OPERATORS]  # noqa: PLR2004
    return tuple(dict.fromkeys(found))[:MAX_WORDS]
