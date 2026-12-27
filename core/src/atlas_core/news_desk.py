"""Small offline briefing from a dated editorial catalogue, never a claim of live coverage."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from importlib import resources
from typing import Any
from urllib.parse import urlsplit, urlunsplit

MAX_AGE = timedelta(days=30)
MAX_STORIES = 8
_SOURCE_ROLES = ("announcement", "availability", "usage", "analysis")
_TRUSTED_HOSTS = frozenset({"openai.com", "help.openai.com", "learn.chatgpt.com", "blog.google", "www.anthropic.com"})


@dataclass(frozen=True)
class Source:
    """A news source: its address, its publisher and its role in the briefing."""

    url: str
    publisher: str
    role: str


@dataclass(frozen=True)
class Story:
    """A news story: its key, its title and its publication date."""

    key: str
    title: str
    published: date
    topic: str
    changed: str
    matters: str
    sources: tuple[Source, ...]


def _canonical(url: str) -> str | None:
    try:
        split = urlsplit(url)
        if split.scheme != "https" or split.netloc not in _TRUSTED_HOSTS or not split.path or split.path == "/":
            return None
        return urlunsplit(("https", split.netloc, split.path.rstrip("/"), "", ""))
    except ValueError:
        return None


def _sources(rows: list[dict[str, str]]) -> tuple[Source, ...]:
    found: dict[str, Source] = {}
    disputed = set()
    for row in rows:
        url = _canonical(row["url"])
        if url is not None and row["role"] in _SOURCE_ROLES and row["publisher"].strip():
            source = Source(url, row["publisher"], row["role"])
            if url in found and found[url] != source:
                disputed.add(url)  # do not silently relabel one source as an announcement rather than analysis
            found.setdefault(url, source)
    return tuple(
        sorted(
            (source for url, source in found.items() if url not in disputed),
            key=lambda source: (_SOURCE_ROLES.index(source.role), source.publisher, source.url),
        )
    )


def _stories(rows: list[dict[str, Any]]) -> tuple[Story, ...]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row["key"], []).append(row)
    fields = ("title", "published", "topic", "changed", "matters")
    events: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for copies in groups.values():
        first = copies[0]
        if any(any(row[field] != first[field] for field in fields) for row in copies):
            continue  # same event key must not hide a conflicting date, title or claim
        # A first-party editorial catalogue may give identical coverage different keys.
        # Only exact claims merge: no inference that different headlines about one topic are one event.
        events.setdefault(tuple(first[field] for field in fields), []).extend(copies)
    result = []
    for copies in events.values():
        first = copies[0]
        sources = _sources([source for row in copies for source in row["sources"]])
        if not any(source.role == "announcement" for source in sources):
            continue
        key = min(row["key"] for row in copies)
        result.append(Story(key, first["title"], date.fromisoformat(first["published"]), first["topic"], first["changed"], first["matters"], sources))
    return tuple(result)


def briefing(
    as_of: date, *, follow: frozenset[str] = frozenset(), mute: frozenset[str] = frozenset(), limit: int | None = MAX_STORIES
) -> tuple[date, tuple[Story, ...]]:
    """Build the news briefing for a date from the bundled catalogue, applying the followed and muted sources."""
    catalogue = json.loads(resources.files("atlas_core").joinpath("news_catalogue.json").read_text(encoding="utf-8"))
    cutoff = date.fromisoformat(catalogue["through"])
    if as_of < cutoff:
        return cutoff, ()
    candidates = [
        story
        for story in _stories(catalogue["stories"])
        if as_of - MAX_AGE <= story.published <= cutoff and story.topic not in mute and (not follow or story.topic in follow)
    ]
    ranked = sorted(candidates, key=lambda story: (-story.published.toordinal(), story.key))
    return cutoff, tuple(ranked if limit is None else ranked[:limit])


def briefing_payload(as_of: date, *, follow: frozenset[str] = frozenset(), mute: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Return the briefing payload for a date, limited to the top stories, with follow and mute applied."""
    cutoff, every = briefing(as_of, follow=follow, mute=mute, limit=None)
    stories = every[:MAX_STORIES]
    return {
        "catalogue_through": cutoff.isoformat(),
        "omitted": len(every) - len(stories),  # PRD-Q09: never a silent cap
        "stories": [
            {
                "id": story.key,
                "title": story.title,
                "published": story.published.isoformat(),
                "topic": story.topic,
                "changed": story.changed,
                "matters": story.matters,
                "sources": [{"url": source.url, "publisher": source.publisher, "role": source.role} for source in story.sources],
            }
            for story in stories
        ],
    }
