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
from .mail_attachment_facts import total_amount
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
    groups = (
        money_cards(money),
        document_cards(documents),
        mail_cards(mail),
        attachment_cards(attachments),
        (trip_cards(trips) + travel_cards(travel))[:2],
        health_cards(health),
    )
    cards = [card for group in groups for card in group[:2]]  # at most two per area so one source cannot crowd out the others
    return cards[:MAX_CARDS]


def facts(cards: Sequence[Mapping[str, str]]) -> list[str]:
    """The text the model may use: each card's computed text only. No file or document name and no mail title is sent."""
    return [f"{index}|{card['kind']}|{card['title']}|{card['value']}|{card['detail']}" for index, card in enumerate(cards, 1)]


def _numbers(text: str) -> set[str]:
    return {match.replace(",", ".") for match in NUMBER.findall(text)}


def _words(text: str) -> int:
    return len(text.split())


def apply_wording(cards: Sequence[dict[str, str]], reply: str) -> list[dict[str, str]]:
    """Take the model's `N|title|detail` lines. A line replaces a card's wording only when it is short and invents no number."""
    out = [dict(card) for card in cards]
    for line in reply.splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != len(("day", "month", "year")) or not parts[0].isdigit():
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


# -- Today: a short mix of every granted area, ordered by the model -------------------------------------------------------------------------


def bill_card(summary: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The planned bills due by the month end, from the Finance month-end projection (computed by code)."""
    projection = (summary or {}).get("month_end") if summary and summary.get("state") == "ready" else None
    if summary is None or not projection or not int(projection.get("bill_count", 0)):
        return []
    currency = str(summary.get("currency", "EUR"))
    owed = Decimal(str(projection["bills_due"]))
    return [_card("money", "Bills due this month", f"{currency} {owed:,.2f}", f"{projection['bill_count']} planned bills by {projection['month_end']}")]


def latest_reading_card(summary: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The most recent health reading across the measures, with its measure, value and date (computed by code)."""
    if not summary or summary.get("state") != "ready":
        return []
    measured = [m for m in summary.get("measures", []) if m.get("latest")]
    if not measured:
        return []
    newest = max(measured, key=lambda m: str(m["latest"]["date"]))
    return [_card("wellbeing", "Latest reading", f"{newest['latest']['value']} {newest['unit']}", f"{newest['measure']} on {newest['latest']['date']}")]


def next_trip_card(trips: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """The nearest upcoming trip: its name, the destination and the days to go (trip_weather computes the days and the weather)."""
    if not trips:
        return []
    first = trips[0]
    return [_card("travel", "Next trip", str(first.get("title") or first["destination"]), f"{first['destination']} · {days_text(first)}")]


def spending_split(txs: Iterable[Tx], today: date) -> tuple[str, Decimal, Decimal]:
    """(currency, expense today, usual day). The currency is the one of the newest expense (EUR when there is none), and only that currency is
    summed: amounts of different currencies are never added. The usual day is the mean daily expense of the SPENDING_WINDOW days before today
    (a day with none counts as zero). Income is left out. Exact sums; the mean is rounded only when it is shown."""
    expenses = [tx for tx in txs if tx.kind == "expense"]
    newest = max(expenses, key=lambda tx: tx.day) if expenses else None
    currency = (newest.currency if newest else "") or "EUR"
    first, now = (today - timedelta(days=SPENDING_WINDOW)).isoformat(), today.isoformat()
    spent_today, spent_before = Decimal(0), Decimal(0)
    for tx in expenses:
        if tx.currency != currency:
            continue
        if tx.day == now:
            spent_today += tx.amount
        elif first <= tx.day < now:
            spent_before += tx.amount
    return currency, spent_today, spent_before / SPENDING_WINDOW


def spending_today_card(spending: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The expense so far today against the usual day (the mean daily expense before today). Sums and the percentage are computed by code."""
    if not spending or spending.get("state") != "ready":
        return []
    currency = str(spending.get("currency", "EUR"))
    today, usual = Decimal(str(spending["today"])), Decimal(str(spending["usual"]))
    if today == 0 and usual == 0:
        return []
    if usual == 0:
        detail = "Nothing spent on a usual day"
    else:
        percent = ((today - usual) / usual * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if percent == 0:
            detail = f"Level with a usual day of {currency} {usual:,.2f}"
        else:
            detail = f"{abs(percent)}% {'above' if percent > 0 else 'below'} a usual day of {currency} {usual:,.2f}"
    return [_card("money", "Spending today", f"{currency} {today:,.2f}", detail)]


def health_change_card(week: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The newest reading of the last seven days against that window's own average, for one measure with at least two readings (computed by code)."""
    if not week or week.get("state") != "ready":
        return []
    measured = [m for m in week.get("measures", []) if m.get("latest") and int(m.get("count", 0)) >= MIN_TO_COMPARE and m.get("average") is not None]
    if not measured:
        return []
    newest = max(measured, key=lambda m: (str(m["latest"]["date"]), str(m["measure"])))
    latest, average = Decimal(str(newest["latest"]["value"])), Decimal(str(newest["average"]))
    change = (latest - average).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "+" if change > 0 else ""
    return [
        _card(
            "wellbeing",
            "Change from 7-day average",
            f"{sign}{change} {newest['unit']}",
            f"{newest['measure']} on {newest['latest']['date']}, average {average} {newest['unit']}",
        )
    ]


def recent_document_card(documents: Sequence[Mapping[str, Any]] | None, today: date | None) -> list[dict[str, str]]:
    """The documents whose indexed date falls in the last RECENT_DAYS days, counted by code. The index holds names and dates only: no name is shown."""
    if not documents or today is None:
        return []
    first, last = (today - timedelta(days=RECENT_DAYS - 1)).isoformat(), today.isoformat()
    recent = [d for d in documents if d.get("modified") and first <= str(d["modified"])[:10] <= last]
    if not recent:
        return []
    newest = max(str(d["modified"])[:10] for d in recent)
    return [_card("papers", "Recent documents", str(len(recent)), f"Newest dated {newest}")]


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
        (mail_cards(mail) + attachment_cards((mail or {}).get("attachments")))[:2],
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
