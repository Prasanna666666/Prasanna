"""Read a local owner-selected RSS/Atom file without fetching, executing or storing it."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree.ElementTree import Element, ParseError, tostring  # nosec B405 - XML types only; parsing uses defusedxml

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

MAX_BYTES = 24_000  # a feed file the owner pastes or uploads
PUBLIC_BYTES = 512 * 1024  # a feed fetched from a site the owner allowed
MAX_ENTRIES = 12_000
MAX_DISPLAY = 25
MAX_CONFLICTS = 12
MAX_VARIANTS = 3
MAX_TITLE = 250
MAX_URL = 500
MAX_AGE = timedelta(days=30)
# Every feed entry is either counted in `accepted` or in exactly one of these closed rejection reasons (UC-053): invalid = no usable title, date or https link;
# conflict = its article has differing variants; outside_window = older than MAX_AGE or in the future; duplicate = an identical copy of an accepted entry.
REJECTION_REASONS = ("invalid", "outside_window", "duplicate", "conflict")
_DECLARATION = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)
_COVERAGE_TYPES = {"announcement": "announcement", "official announcement": "announcement", "analysis": "analysis", "rumor": "rumour", "rumour": "rumour"}
_SOURCE_TEXT_LIMIT = 480
_SOURCE_TEXT_INPUT_LIMIT = 4200
_INSTRUCTION = re.compile(r"\b(ignore|disregard)\s+(all|any|previous)|\b(system prompt|developer message|send the files)\b", re.IGNORECASE)
_PUBLIC_ARTICLE_KEYS = frozenset({"id", "p", "article", "articleId", "story", "storyId", "v"})
_TRACKING_KEYS = frozenset({"tracking", "ref", "fbclid", "gclid", "mc_cid", "mc_eid"})
_PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{1,96}")
_HOST = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", re.ASCII)


def _tag(node: Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _children(node: Element) -> dict[str, Element]:
    found: dict[str, Element] = {}
    for child in node:
        key = _tag(child)
        if key == "link" and child.get("rel", "alternate") != "alternate":
            continue
        found.setdefault(key, child)
    return found


def _text(node: Element | None) -> str:
    return "" if node is None else " ".join(" ".join(node.itertext()).split())


def _article_url(value: str) -> str | None:
    try:
        split = urlsplit(value)
        host = split.hostname
        if split.scheme != "https" or not host or not _HOST.fullmatch(host) or split.netloc.casefold() != host:
            return None
        allowed = {}
        for key, part in parse_qsl(split.query, keep_blank_values=True, max_num_fields=20):
            if key.casefold() in _TRACKING_KEYS or key.casefold().startswith("utm_"):
                continue
            if key not in _PUBLIC_ARTICLE_KEYS or key in allowed or not _PUBLIC_ID.fullmatch(part):
                return None  # dropping an unknown parameter could merge distinct articles or reveal a token
            allowed[key] = part
        if split.path in ("", "/") and not allowed:
            return None
        return urlunsplit(("https", host, split.path or "/", urlencode(sorted(allowed.items())), ""))
    except ValueError:
        return None


def _published(stamp: str) -> datetime | None:
    try:
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            when = parsedate_to_datetime(stamp)
        return None if when.utcoffset() is None else when.astimezone(UTC).replace(microsecond=0)
    except (ValueError, TypeError, OverflowError):
        return None


class _PlainExcerpt(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = False

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        """Start an HTML tag and hide the text that follows inside script, style, template and noscript elements."""
        if tag.rsplit(":", 1)[-1] in {"script", "style", "template", "noscript"}:
            self.hidden = True

    def handle_endtag(self, tag: str) -> None:
        """End an HTML tag and unhide the text once a script, style, template or noscript element closes."""
        if tag.rsplit(":", 1)[-1] in {"script", "style", "template", "noscript"}:
            self.hidden = False

    def handle_data(self, data: str) -> None:
        """Collect text data unless it lies inside a hidden element."""
        if not self.hidden:
            self.parts.append(data)


def _source_excerpt(node: Element | None) -> str | None:
    raw = "" if node is None else (tostring(node, encoding="unicode") if len(node) else node.text or "")
    if not raw or len(raw) > _SOURCE_TEXT_INPUT_LIMIT or _INSTRUCTION.search(raw):
        return None
    reader = _PlainExcerpt()
    try:
        reader.feed(raw)
        reader.close()
    except (AssertionError, ValueError):
        return None
    words = " ".join(" ".join(reader.parts).split())
    if not words or _INSTRUCTION.search(words):
        return None
    return words if len(words) <= _SOURCE_TEXT_LIMIT else words[: _SOURCE_TEXT_LIMIT - 1].rstrip() + "…"


def _publisher_category(node: Element) -> str | None:
    def kinds() -> Iterator[str]:
        for field in node:
            if _tag(field) == "category":
                tag = (field.get("term") or _text(field)).strip().casefold()
                if tag in _COVERAGE_TYPES:
                    yield _COVERAGE_TYPES[tag]

    recognized = set(kinds())
    return next(iter(recognized)) if len(recognized) == 1 else None


def _out_of_scope(title: str, url: str, published: datetime | None, now: datetime, windowed: bool) -> bool:
    if not title or len(title) > MAX_TITLE or not url or len(url) > MAX_URL or published is None:
        return True
    return windowed and not now - MAX_AGE <= published <= now


def _item_extras(node: Element, fields: dict[str, Element], published: datetime, now: datetime) -> dict[str, str]:
    extras: dict[str, str] = {}
    if kind := _publisher_category(node):
        extras["publisher_category"] = kind
    source = next((fields[name] for name in ("description", "summary") if name in fields), None)
    if excerpt := _source_excerpt(source):
        extras["publisher_excerpt"] = excerpt
    if (updated := _published(_text(fields.get("updated")))) is not None and published < updated <= now:
        extras["reported_updated_at"] = updated.isoformat()
    return extras


def _item(node: Element, now: datetime, *, windowed: bool = True) -> dict[str, str] | None:
    fields = _children(node)
    title = _text(fields.get("title"))
    date_field = next((name for name in ("published", "pubDate", "updated") if name in fields), "")
    published = _published(_text(fields.get(date_field)))
    link = fields.get("link")
    url = _article_url((link.get("href") or _text(link)) if link is not None else "")
    if title is None or url is None or published is None or _out_of_scope(title, url, published, now, windowed):
        return None
    result = {
        "id": hashlib.sha256(url.encode()).hexdigest()[:24],
        "title": title,
        "published": published.isoformat(),
        "reported_date_kind": "updated" if date_field == "updated" else "published",
        "source_url": url,
    }
    result.update(_item_extras(node, fields, published, now))
    return result


def _rejections(per_entry: list[dict[str, str] | None], variants: dict[str, list[dict[str, str]]], in_window: set[str]) -> dict[str, int]:
    """Every entry is counted exactly once: accepted (not counted here), or one closed rejection reason. Accepted = one per in-window, unconflicted article."""
    rejected = dict.fromkeys(REJECTION_REASONS, 0)
    accepted_ids: set[str] = set()
    for row in per_entry:
        reason = None
        if row is None:
            reason = "invalid"
        elif len(variants[row["id"]]) > 1:
            reason = "conflict"
        elif row["id"] not in in_window:
            reason = "outside_window"
        elif row["id"] in accepted_ids:
            reason = "duplicate"
        else:
            accepted_ids.add(row["id"])
        if reason is not None:
            rejected[reason] += 1
    return rejected


def _feed_parent(text: str, limit: int) -> Any:
    """The element holding the entries of an RSS or Atom feed; ValueError for anything else."""
    if len(text.encode("utf-8")) > limit or _DECLARATION.search(text):
        raise ValueError("invalid feed")
    try:
        root = ElementTree.fromstring(text.lstrip("\ufeff"), forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ParseError, DefusedXmlException):
        raise ValueError("invalid feed") from None
    kind = _tag(root)
    parent = _children(root).get("channel") if kind == "rss" else root if kind == "feed" else None
    if parent is None:
        raise ValueError("invalid feed")
    return parent


def _gather_variants(candidates: list[Any], now: datetime) -> tuple[dict[str, list[dict[str, str]]], set[str], list[dict[str, str] | None]]:
    """Every valid entry grouped by id, the ids inside the window, and one row (or None) per candidate in feed order."""
    variants: dict[str, list[dict[str, str]]] = {}
    in_window: set[str] = set()  # ids of rows inside the 30-day window; out-of-window rows still take part in conflict detection
    per_entry: list[dict[str, str] | None] = []  # one per candidate entry, in feed order; None for an invalid entry
    for node in candidates:  # the 24 KB envelope already bounds work; later entries can change deduplication and recency
        row = _item(node, now, windowed=False)
        per_entry.append(row)
        if row is not None:
            found = variants.setdefault(row["id"], [])
            if row not in found:
                found.append(row)
            if now - MAX_AGE <= datetime.fromisoformat(row["published"]) <= now:
                in_window.add(row["id"])
    return variants, in_window, per_entry


def _conflict_entries(disputed: list[list[dict[str, str]]]) -> tuple[list[dict[str, Any]], int]:
    conflicts = [
        {"id": rows[0]["id"], "variants": rows[:MAX_VARIANTS], "omitted_variants": max(0, len(rows) - MAX_VARIANTS)} for rows in disputed[:MAX_CONFLICTS]
    ]
    return conflicts, max(0, len(disputed) - MAX_CONFLICTS)


def imported_feed(text: str, now: datetime, *, limit: int = MAX_BYTES) -> dict[str, Any]:
    """The result is labelled as imported source claims, not factual verification or a live feed."""
    parent = _feed_parent(text, limit)
    candidates = [child for child in parent if _tag(child) in ("item", "entry")]
    if len(candidates) > MAX_ENTRIES:
        raise ValueError("invalid feed")
    variants, in_window, per_entry = _gather_variants(candidates, now)
    shown = [items[0] for key, items in variants.items() if len(items) == 1 and key in in_window]
    disputed = [items for items in variants.values() if len(items) > 1]
    shown.sort(key=lambda r: (r["published"], r["id"]), reverse=True)
    result = {
        "entry_count": len(candidates),
        "accepted": len(shown),
        "rejected": _rejections(per_entry, variants, in_window),
        "headlines": shown[:MAX_DISPLAY],
        "omitted": max(0, len(shown) - MAX_DISPLAY),
    }
    if disputed:
        result["conflicts"], result["conflicts_omitted"] = _conflict_entries(disputed)
    return result
