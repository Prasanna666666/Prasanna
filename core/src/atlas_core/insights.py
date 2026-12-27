"""INS-01: insight cards for Money, Documents, Mail, Travel and Health.

Every number, total, change, count and date is computed here by code from the inputs the Core has already checked against the owner's
grants. The local model only rewords a card's `title` and `detail`, and a reworded card is kept only when it has no number the code did
not compute for that card. A card's `value` is never model text."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .finance_calc import MONEY_DOMAIN
from .mail_attachment_facts import total_amount
from .health_calc import HEALTH_DOMAIN
from .rules import load_rules
from .trip_weather import card_detail, temperature_text

MAX_CARDS = 5
MAX_WORDS = 11  # each reworded field stays under 12 words
MAX_NAME = 40  # a document or mail title shown to the model, cut to this many characters
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_RULES = load_rules().raw  # the source names are policy data, never written here
KINDS = ("money", "papers", "inbox", "travel", "wellbeing")
ACTIONS = {"money": "Open Money", "papers": "Open Documents", "inbox": "Open Mail", "travel": "Open Travel", "wellbeing": "Open Health"}
SOURCES = {
    "money": MONEY_DOMAIN,
    "papers": _RULES["document_index_source"],
    "inbox": _RULES["mail_index_source"],
    "travel": _RULES["document_index_source"],
    "wellbeing": HEALTH_DOMAIN,
}


def _card(kind: str, title: str, value: str, detail: str) -> dict[str, str]:
    return {"kind": kind, "title": title, "value": value, "detail": detail, "source": SOURCES[kind], "action": ACTIONS[kind]}


def _short(name: str) -> str:
    return name if len(name) <= MAX_NAME else name[: MAX_NAME - 1] + "…"


def money_cards(summary: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Latest month's spending and its exact change on the month before, both from the Finance summary's exact sums."""
    if not summary or summary.get("state") != "ready" or not summary.get("months"):
        return []
    currency = str(summary.get("currency", "EUR"))
    months = list(summary["months"])
    last = months[-1]
    total = Decimal(str(last["total"]))
    cards = [_card("money", f"Spending in {last['month']}", f"{currency} {total:,.2f}", f"Across {summary.get('transaction_count', 0)} transactions")]
    if len(months) >= 2:
        previous = months[-2]
        before = Decimal(str(previous["total"]))
        change = total - before
        if before:
            percent = (change / before * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            trend = "flat" if change == 0 else ("up" if change > 0 else "down")
            detail = f"{trend} {abs(percent)}% on {previous['month']}" if trend != "flat" else f"Flat on {previous['month']}"
            cards.append(_card("money", "Change on last month", f"{'+' if change > 0 else ''}{currency} {change:,.2f}", detail))
    return cards


def document_cards(documents: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """The indexed document count and the date of the newest one, read from the index's own dates."""
    if documents is None:
        return []
    dated = [d for d in documents if d.get("modified")]
    cards = [_card("papers", "Documents indexed", str(len(documents)), f"Newest: {_short(documents[0]['title'])}" if documents else "Nothing indexed yet")]
    if dated:
        newest = max(str(d["modified"])[:10] for d in dated)
        cards.append(_card("papers", "Latest document date", newest, f"{len(dated)} dated documents"))
    return cards


def mail_cards(mail: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Owner-actionable mail: the count, the most common kind and the earliest dated item. Empty while no mailbox is connected."""
    if not mail or mail.get("state") != "available" or not mail.get("items"):
        return []
    items = list(mail["items"])
    kinds: dict[str, int] = {}
    for item in items:
        kinds[str(item.get("kind", "item"))] = kinds.get(str(item.get("kind", "item")), 0) + 1
    top = max(kinds, key=lambda k: (kinds[k], k))
    dates = sorted(str(item["date"])[:10] for item in items if item.get("date"))
    detail = f"Most common: {top.replace('_', ' ')} ({kinds[top]})"
    cards = [_card("inbox", "Mail to act on", str(len(items)), detail)]
    if dates:
        cards.append(_card("inbox", "Earliest dated item", dates[0], f"{len(dates)} items have a date"))
    return cards


def attachment_cards(attachments: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """Two cards at most: the attachment count, and the earliest due date with the exact amount total. Computed from the attachment facts; names and senders are never card text."""
    if not attachments:
        return []
    priced = [a for a in attachments if a.get("amount")]
    dues = sorted(str(a["due"]) for a in attachments if a.get("due"))
    cards = [_card("inbox", "Mail attachments", str(len(attachments)), f"{len(priced)} with an amount, {len(dues)} with a due date")]
    if dues:
        total = f"Bills total {total_amount(priced):,.2f}" if priced else "The earliest due date in mail attachments"
        cards.append(_card("inbox", "Next attachment due", dues[0], total))
    return cards


def travel_cards(evidence: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The travel quotes read from the owner's travel papers, and how many papers could not be read."""
    if not evidence or evidence.get("state") not in ("ready", "partial"):
        return []
    quotes, unread = len(evidence.get("quotes", [])), len(evidence.get("unread", []))
    if not quotes and not unread:
        return []
    detail = f"{unread} papers could not be read" if unread else "All travel papers read"
    return [_card("travel", "Travel quotes", str(quotes), detail)]


def trip_cards(trips: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """The weather at the nearest upcoming trip's destination (trip_weather computes every number; the facts come from its weather_facts)."""
    if not trips:
        return []
    first = trips[0]
    return [_card("travel", "Weather at destination", temperature_text(first), card_detail(first))]


def health_cards(summary: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Health readings counted by code, per measure."""
    if not summary or summary.get("state") != "ready":
        return []
    readings, measures = int(summary.get("reading_count", 0)), len(summary.get("measures", []))
    if not readings:
        return []
    return [_card("wellbeing", "Health readings", str(readings), f"Across {measures} measures")]


def compute_cards(
    *,
    money: Mapping[str, Any] | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
    mail: Mapping[str, Any] | None = None,
    travel: Mapping[str, Any] | None = None,
    health: Mapping[str, Any] | None = None,
    trips: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Up to MAX_CARDS cards, in a fixed order, from the granted inputs only. A missing or ungranted input contributes nothing."""
    attachments = (mail or {}).get("attachments")
    groups = (money_cards(money), document_cards(documents), mail_cards(mail), attachment_cards(attachments), (trip_cards(trips) + travel_cards(travel))[:2], health_cards(health))
    cards = [card for group in groups for card in group[:2]]  # at most two per area so one source cannot crowd out the others
    return cards[:MAX_CARDS]


def facts(cards: Sequence[Mapping[str, str]], documents: Sequence[Mapping[str, Any]] = ()) -> list[str]:
    """The text the model may use: each card's computed text, plus at most three short document names. Mail carries no titles, so none is sent."""
    lines = [f"{index}|{card['kind']}|{card['title']}|{card['value']}|{card['detail']}" for index, card in enumerate(cards, 1)]
    return lines + [f"name|{_short(str(d['title']))}" for d in list(documents)[:3]]


def _numbers(text: str) -> set[str]:
    return {match.replace(",", ".") for match in NUMBER.findall(text)}


def _words(text: str) -> int:
    return len(text.split())


def apply_wording(cards: Sequence[dict[str, str]], reply: str) -> list[dict[str, str]]:
    """Take the model's `N|title|detail` lines. A line replaces a card's wording only when it is short and invents no number."""
    out = [dict(card) for card in cards]
    for line in reply.splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or not parts[0].isdigit():
            continue
        index = int(parts[0]) - 1
        if not 0 <= index < len(out):
            continue
        title, detail = parts[1], parts[2]
        if not title or not detail or _words(title) > MAX_WORDS or _words(detail) > MAX_WORDS:
            continue
        original = out[index]
        allowed = _numbers(" ".join((original["value"], original["title"], original["detail"])))
        if not _numbers(f"{title} {detail}") <= allowed:
            continue  # a number the code did not compute for this card: keep the computed wording
        out[index] = original | {"title": title, "detail": detail}
    return out


