"""INS-01: insight cards for Money, Documents, Mail, Travel and Health.

Every number, total, change, count and date is computed here by code from the inputs the Core has already checked against the owner's
grants. The local model only rewords a card's `title` and `detail`, and a reworded card is kept only when it has no number the code did
not compute for that card. A card's `value` is never model text."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .finance_calc import MONEY_DOMAIN, Tx
from .health_calc import HEALTH_DOMAIN
from .rules import load_rules
from .trip_weather import card_detail, days_text, temperature_text

MAX_CARDS = 5
MIN_TO_COMPARE = 2  # months or readings needed before one can be compared with another
TODAY_ITEMS = 5  # the Today list holds at most this many items (the PageView contract bounds insights at five)
TODAY_PER_KIND = 2  # and at most this many from one area, so no single source fills it
TODAY_MIN = 3  # the model picks three to five items; fewer valid picks are padded from the fixed fallback order
RECENT_DAYS = 7  # a document counts as recent when its indexed date falls in the last seven days
SPENDING_WINDOW = 30  # the usual day is the mean daily expense over the thirty days before today
FILE_LIKE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z]{2,4}\b")  # a file name or extension: never a headline
URL_LIKE = re.compile(r"https?://|www\.", re.IGNORECASE)
HEADLINE_LINE = re.compile(r"^\s*(\d+)\s*\|\s*(.+?)\s*$")
WORDING_INSTRUCTION = (
    "Rewrite each numbered line as a short title and one short detail, each under twelve words. Reply with one line per numbered line: "
    "the line number, a pipe, the title, a pipe, the detail. For example: 1|Spending is up|A little more than last month"
)
TODAY_INSTRUCTION = (
    "Pick the three to five numbered lines most worth the owner's attention today. For each pick, write one short headline (under twelve words) "
    "using only that line's facts. Reply with one line per pick: the line number, a pipe, then the headline. Nothing else."
)
MAX_WORDS = 11  # each reworded field stays under 12 words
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


def money_cards(summary: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Latest month's spending and its exact change on the month before, both from the Finance summary's exact sums."""
    if not summary or summary.get("state") != "ready" or not summary.get("months"):
        return []
    currency = str(summary.get("currency", "EUR"))
    months = list(summary["months"])
    last = months[-1]
    total = Decimal(str(last["total"]))
    cards = [_card("money", f"Spending in {last['month']}", f"{currency} {total:,.2f}", f"Across {summary.get('transaction_count', 0)} transactions")]
    if len(months) >= MIN_TO_COMPARE:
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
    """The indexed document count and the date of the newest one, read from the index's own dates. File names are never card text (they are internal source names)."""
    if documents is None:
        return []
    dated = [d for d in documents if d.get("modified")]
    cards = [_card("papers", "Documents indexed", str(len(documents)), "Nothing indexed yet" if not documents else f"{len(dated)} with a date")]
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
    owed = sorted((str(item["due"]), str(item.get("amount") or "")) for item in items if item.get("due"))
    if owed:  # what the mail or its attached files say is due says more than when a mail was sent
        cards.append(_card("inbox", "Next due", owed[0][0], f"Amount {owed[0][1]}" if owed[0][1] else f"{len(owed)} with a due date"))
    elif dates:
        cards.append(_card("inbox", "Earliest dated item", dates[0], f"{len(dates)} items have a date"))
    return cards


def today_candidates(  # noqa: PLR0913 - one named input per source
    *,
    money: Mapping[str, Any] | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
    mail: Mapping[str, Any] | None = None,
    travel: Mapping[str, Any] | None = None,
    health: Mapping[str, Any] | None = None,
    trips: Sequence[Mapping[str, Any]] | None = None,
    spending: Mapping[str, Any] | None = None,
    health_week: Mapping[str, Any] | None = None,
    today: date | None = None,
) -> list[dict[str, str]]:
    """Every card the Today page may choose from, across the granted inputs only (an ungranted or missing input contributes nothing).
    `spending` (money grant), `health_week` (Health grant) and `today` (the owner's date) are optional; without them their cards are not made."""
    groups = (
        spending_today_card(spending) + money_cards(money)[:2] + bill_card(money),  # today's spending first: the most time-relevant money card
        recent_document_card(documents, today) + document_cards(documents)[:2],
        mail_cards(mail)[:2],
        next_trip_card(trips) + travel_cards(travel)[:1],
        health_cards(health) + latest_reading_card(health) + health_change_card(health_week),
    )
    return [card for group in groups for card in group]


def _headline_ok(text: str, card: Mapping[str, str]) -> bool:
    """A headline is short, names no file, carries no link, and invents no number: every number in it is one the code computed for this card."""
    if not text or _words(text) > MAX_WORDS or FILE_LIKE.search(text) or URL_LIKE.search(text):
        return False
    return _numbers(text) <= _numbers(" ".join((card["value"], card["title"], card["detail"])))


def parse_headlines(reply: str, cards: Sequence[Mapping[str, str]]) -> list[tuple[int, str]]:
    """The model's picks: `N|headline` lines. Unknown, repeated or invalid lines are dropped; at most TODAY_ITEMS picks are kept, in the model's order."""
    picks: list[tuple[int, str]] = []
    seen: set[int] = set()
    for line in reply.splitlines():
        match = HEADLINE_LINE.match(line)
        if not match:
            continue
        index, text = int(match.group(1)) - 1, match.group(2).strip()
        if not 0 <= index < len(cards) or index in seen or not _headline_ok(text, cards[index]):
            continue
        seen.add(index)
        picks.append((index, text))
        if len(picks) == TODAY_ITEMS:
            break
    return picks


def today_pick(cards: Sequence[dict[str, str]], reply: str) -> list[dict[str, str]]:
    """The Today items: the model's valid picks, each with its headline as the title. Fewer than TODAY_MIN valid picks are padded from the fixed
    fallback order (today_mix), so the page never shows fewer than three items when there are three to show."""
    chosen: list[dict[str, str]] = []
    keys: set[tuple[str, ...]] = set()
    for index, headline in parse_headlines(reply, cards):
        card = dict(cards[index]) | {"title": headline}
        chosen.append(card)
        keys.add((cards[index]["kind"], cards[index]["title"], cards[index]["value"], cards[index]["detail"]))
    for card in today_mix(cards):
        if len(chosen) >= TODAY_MIN:
            break
        key = (card["kind"], card["title"], card["value"], card["detail"])
        if key not in keys:
            keys.add(key)
            chosen.append(card)
    return chosen[:TODAY_ITEMS]


def parse_order(reply: str, count: int) -> list[int]:
    """The model's ordering: the card numbers in the order it gives them. Unknown or repeated numbers are dropped; an empty result keeps the code's order."""
    seen: list[int] = []
    for number in re.findall(r"\d+", reply):
        index = int(number) - 1
        if 0 <= index < count and index not in seen:
            seen.append(index)
    return seen


def today_mix(cards: Sequence[dict[str, str]], order: Sequence[int] | None = None) -> list[dict[str, str]]:
    """The Today list: the cards in the model's order (the code's order when there is none), first one from each granted area so every
    area with data is shown, then more up to TODAY_PER_KIND per area and TODAY_ITEMS in all. Not a fixed finance-first order."""
    ranked_indexes = list(order or []) + [i for i in range(len(cards)) if i not in set(order or [])]
    ranked = [cards[i] for i in ranked_indexes]
    chosen: list[int] = []
    for index, card in enumerate(ranked):
        if not any(ranked[j]["kind"] == card["kind"] for j in chosen):
            chosen.append(index)
    for index, card in enumerate(ranked):
        if index not in chosen and sum(ranked[j]["kind"] == card["kind"] for j in chosen) < TODAY_PER_KIND:
            chosen.append(index)
        if len(chosen) >= TODAY_ITEMS:
            break
    return [dict(ranked[j]) for j in sorted(chosen)[:TODAY_ITEMS]]
