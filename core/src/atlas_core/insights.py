"""INS-01: insight cards for Money, Documents, Mail, Travel and Health.

Every number, total, change, count and date is computed here by code from the inputs the Core has already checked against the owner's
grants. The local model only rewords a card's `title` and `detail`, and a reworded card is kept only when it has no number the code did
not compute for that card. A card's `value` is never model text."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import entries
from .finance_calc import MONEY_DOMAIN, CalcError, Tx, total
from .findings import link_findings, memories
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
    "Pick the three to five numbered lines most worth the owner's attention today. Prefer what costs money, what cannot wait and what links two things. For each pick, write one short headline (under twelve words) "
    "using only that line's facts. Reply with one line per pick: the line number, a pipe, then the headline. Nothing else."
)
PICK_INSTRUCTION = (
    "Rank the numbered lines and give the top three for the owner today: what matters most today first, then what is most surprising or useful. "
    "Prefer what they would not have noticed themselves. "
    "Reply with the three line numbers only, the best first, separated by commas."
)
PICKED = 3  # a page tells the top three of the day
MAX_WORDS = 11  # each reworded field stays under 12 words
WORDING_PARTS = 3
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


def mail_cards(mail: Mapping[str, Any] | None, today: date | None = None) -> list[dict[str, str]]:
    """Owner-actionable live mail and safety-checked attachment facts, with numbers computed here."""
    if not mail or mail.get("state") != "available":
        return []
    items = list(mail.get("items") or [])
    attachments = list(mail.get("attachments") or [])
    if not items and not attachments:
        return []
    if items and all(item.get("kind") == "message" for item in items):
        cards = [_card("inbox", "Recent mail checked", str(len(items)), "Limited sample from the connected provider")]
    elif items:
        kinds: dict[str, int] = {}
        for item in items:
            kinds[str(item.get("kind", "item"))] = kinds.get(str(item.get("kind", "item")), 0) + 1
        top = max(kinds, key=lambda k: (kinds[k], k))
        cards = [_card("inbox", "Mail to act on", str(len(items)), f"Most common: {top.replace('_', ' ')} ({kinds[top]}); recent provider sample")]
    else:
        cards = []
    dates = sorted(str(item["date"])[:10] for item in items if item.get("date"))
    now = (today or datetime.now(UTC).date()).isoformat()
    owed = sorted(
        [
            (str(item["due"]), str(item.get("amount") or ""), str(item.get("currency") or ""))
            for item in items + attachments
            if str(item.get("due") or "") >= now
        ]
    )
    if owed:
        due, amount, currency = owed[0]
        amount_label = f"{currency} {amount}".strip()
        title = "Overdue" if today is not None and due[:10] < today.isoformat() else "Next due"  # a past day is overdue, never "next"
        cards.append(_card("inbox", title, due, f"Amount {amount_label}" if amount else "Due date in the recent provider sample"))
    elif attachments:
        amounts = [(str(item["amount"]), str(item.get("currency") or "")) for item in attachments if item.get("amount")]
        if amounts:
            amount, currency = amounts[0]
            cards.append(_card("inbox", "Attachment amount", f"{currency} {amount}".strip(), f"{len(amounts)} extracted amounts in reviewed attachments"))
        else:
            cards.append(_card("inbox", "Reviewed attachments", str(len(attachments)), "Safety-checked recent mail attachments"))
    elif dates:
        cards.append(_card("inbox", "Earliest dated item", dates[0], f"{len(dates)} dated items in the recent provider sample"))
    return cards[:2]


LEDGER_KINDS = {"bill": "money", "appointment_travel": "travel", "delivery": "inbox", "reply_owed": "inbox", "deadline": "papers"}


URGENT_DAYS = 3  # this close to its day, or past it, a thing cannot wait
URGENT_SHOWN = 3  # the website's "Cannot wait" row holds three; a further one is an ordinary card, not a hidden one


def _entry_card(kind: str, title: str, value: str, detail: str, found: Sequence[entries.Entry]) -> dict[str, Any]:
    """A card from ledger entries, naming the sources they come from."""
    sources = list(dict.fromkeys(row.source_type for entry in found for row in entry.rows))
    named = f"{detail} · from {', '.join(name.replace('_', ' ') for name in sources)}"
    card = _card(kind, title, value, named[:160])
    mail = _RULES["mail_index_source"]
    return card | {"source": mail if mail in sources else _RULES["document_index_source"]}


def ledger_cards(ledger: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Overdue first, then the nearest coming thing of each kind, from the linked entries; sums per currency, never added across."""
    if not ledger or not ledger.get("entries"):
        return []
    today: date = ledger["today"]
    found = [e for e in ledger["entries"] if e.kind in LEDGER_KINDS]
    cards = []
    late = [e for e in found if e.status(today) == "overdue"]
    if late:
        total = entries.total_text(late)
        detail = total or ", ".join(e.party or e.about for e in late[:3])
        cards.append(_entry_card(LEDGER_KINDS[late[0].kind], "Overdue", str(len(late)), detail or "See the list", late) | {"urgent": True})
    for kind, mapped in LEDGER_KINDS.items():
        coming = next((e for e in found if e.kind == kind and e.status(today) == "upcoming"), None)
        if coming is not None:
            sum_text = entries.money(coming.amount, coming.currency) if coming.amount is not None else ""
            detail = " · ".join(part for part in (coming.party or coming.about, sum_text) if part) or "No name given"
            card = _entry_card(mapped, f"Next {entries.NAMES[kind][0]}", str(coming.due), detail, [coming])
            soon = (date.fromisoformat(str(coming.due)) - today).days <= URGENT_DAYS
            cards.append(card | {"urgent": True} if soon else card)
    return cards


def _today_spending_card(spending: Mapping[str, Any] | None) -> dict[str, str] | None:
    """Show only the exact, code-computed daily spend and comparison returned by Finance."""
    if not spending or spending.get("state") != "ready":
        return None
    currency = spending.get("currency")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return None
    try:
        spent = Decimal(str(spending["today"]))
        usual = Decimal(str(spending["usual"]))
    except (KeyError, ArithmeticError, ValueError):
        return None
    if not spent.is_finite() or not usual.is_finite() or spent < 0 or usual < 0:
        return None
    return _card(
        "money",
        "Spent today",
        f"{currency} {spent.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
        f"Usual day: {currency} {usual.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
    )


def _health_week_card(health_week: Mapping[str, Any] | None) -> dict[str, str] | None:
    """Show the count of recent readings, never an interpretation or health recommendation."""
    if not health_week or health_week.get("state") != "ready":
        return None
    count = health_week.get("reading_count")
    if type(count) is not int or count <= 0:
        return None
    return _card("wellbeing", "Health readings this week", str(count), "Recorded in the last seven days")


def _bill_card(summary: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The planned bills due by the month end, from the Finance month-end projection (computed by code)."""
    projection = (summary or {}).get("month_end") if summary and summary.get("state") == "ready" else None
    if summary is None or not projection or not int(projection.get("bill_count", 0)):
        return []
    owed = f"{summary.get('currency', 'EUR')} {Decimal(str(projection['bills_due'])):,.2f}"
    return [_card("money", "Bills due this month", owed, f"{projection['bill_count']} planned bills by {projection['month_end']}")]


def recent_document_card(documents: Sequence[Mapping[str, Any]] | None, today: date | None) -> list[dict[str, str]]:
    """The documents whose indexed date falls in the last RECENT_DAYS days, counted by code. No file name is shown."""
    if not documents or today is None:
        return []
    first, last = (today - timedelta(days=RECENT_DAYS - 1)).isoformat(), today.isoformat()
    recent = [str(d["modified"])[:10] for d in documents if d.get("modified") and first <= str(d["modified"])[:10] <= last]
    return [_card("papers", "Recent documents", str(len(recent)), f"Newest dated {max(recent)}")] if recent else []


def _next_trip_card(trips: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """The nearest upcoming trip: its name, destination and the days to go (computed by trip_weather); without those facts, the trip count."""
    if not trips:
        return []
    first = trips[0]
    if "destination" not in first or "days_until" not in first:
        return [_card("travel", "Trips on file", str(len(trips)), "Connected travel records")]
    return [_card("travel", "Next trip", str(first.get("title") or first["destination"]), f"{first['destination']} · {days_text(first)}")]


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
    ledger: Mapping[str, Any] | None = None,
    findings: Sequence[dict[str, str]] = (),
) -> list[dict[str, str]]:
    """Every card the Today page may choose from, across the granted inputs only (an ungranted or missing input contributes nothing).
    `spending` (money grant), `health_week` (Health grant) and `today` (the owner's date) are optional; without them their cards are not made."""
    spent = _today_spending_card(spending)
    week = _health_week_card(health_week)
    groups = (
        link_findings(ledger, trips)[:TODAY_PER_KIND],  # the dots between sources lead
        memories(ledger)[:1],
        list(findings),
        ledger_cards(ledger)[:TODAY_PER_KIND],
        ([spent] if spent else []) + money_cards(money) + _bill_card(money),  # today's spending first: the most time-relevant money card
        recent_document_card(documents, today) + document_cards(documents),
        mail_cards(mail, today),
        _next_trip_card(trips) + _simple_domain_cards("travel", travel),
        ([week] if week else []) + _simple_domain_cards("wellbeing", health),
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


def picked(cards: Sequence[dict[str, str]], reply: str) -> list[dict[str, str]]:
    """The cards the model chose, in its order, filled up in the code's order. Only numbers are read from the reply."""
    order = list(dict.fromkeys(int(n) - 1 for n in re.findall(r"\d+", reply) if 0 < int(n) <= len(cards)))
    return [cards[i] for i in [*order, *(i for i in range(len(cards)) if i not in order)][:PICKED]]


def today_pick(cards: Sequence[dict[str, str]], reply: str, exact: Sequence[Mapping[str, str]] = ()) -> list[dict[str, str]]:
    """The Today items: the model's valid picks, each with its headline as the title. Fewer than TODAY_MIN valid picks are padded from the fixed
    fallback order (today_mix), so the page never shows fewer than three items when there are three to show."""
    chosen: list[dict[str, str]] = []
    keys: set[tuple[str, ...]] = set()
    for index, headline in parse_headlines(reply, cards):
        card = dict(cards[index]) if cards[index] in exact else dict(cards[index]) | {"title": headline}
        chosen.append(card)
        keys.add((cards[index]["kind"], cards[index]["title"], cards[index]["value"], cards[index]["detail"]))
    for card in today_mix(cards):
        if len(chosen) >= TODAY_MIN:
            break
        key = (card["kind"], card["title"], card["value"], card["detail"])
        if key not in keys:
            keys.add(key)
            chosen.append(card)
    return _urgent_first(chosen, cards)


def _urgent_first(chosen: Sequence[dict[str, str]], cards: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """What cannot wait leads and is never dropped for the model's picks: code ranks it (overdue before coming). The model's headline stays."""

    def key(card: Mapping[str, str]) -> tuple[str, str, str]:
        return card["kind"], card["value"], card["detail"]

    worded = {key(card): card for card in chosen}
    urgent = [dict(worded.get(key(card), card)) for card in cards if card.get("urgent")]
    taken = {key(card) for card in urgent}
    for card in urgent[URGENT_SHOWN:]:
        del card["urgent"]
    return [*urgent, *(card for card in chosen if key(card) not in taken)][:TODAY_ITEMS]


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
    return _urgent_first([dict(ranked[j]) for j in sorted(chosen)[:TODAY_ITEMS]], cards)


def _words(value: str) -> int:
    """Count whitespace-delimited words in model-proposed display text."""
    return len(value.split())


def _numbers(value: str) -> set[str]:
    """Return numeric tokens so model wording cannot introduce an uncomputed figure."""
    return set(NUMBER.findall(value))


def compute_cards(  # noqa: PLR0913 - one named input per source
    *,
    money: Mapping[str, Any] | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
    mail: Mapping[str, Any] | None = None,
    travel: Mapping[str, Any] | None = None,
    health: Mapping[str, Any] | None = None,
    trips: Sequence[Mapping[str, Any]] | None = None,
    today: date | None = None,
    ledger: Mapping[str, Any] | None = None,
    findings: Sequence[dict[str, str]] = (),
) -> list[dict[str, str]]:
    """Build at most five deterministic cards, with no more than two per granted area."""
    travel_group = _simple_domain_cards("travel", travel)
    if trips:
        travel_group = [_trip_card(trips), *travel_group]
    owed = ledger_cards(ledger)[:2]
    groups = (
        [card for card in owed if card.get("urgent")],
        list(findings)[:PICKED],
        link_findings(ledger, trips)[:1],
        money_cards(money)[:2],
        [card for card in owed if not card.get("urgent")],
        document_cards(documents)[:2],
        mail_cards(mail, today)[:2],
        travel_group[:2],
        _simple_domain_cards("wellbeing", health)[:2],
    )
    cards: list[dict[str, str]] = []
    for group in groups:
        cards.extend(group)
        if len(cards) >= MAX_CARDS:
            break
    return cards[:MAX_CARDS]


def _trip_card(trips: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """WTH-02: the weather at the nearest trip's destination (every number comes from trip_weather); without a weather fact, the trip count."""
    first = trips[0]
    if "temperature_c" not in first:
        return _card("travel", "Trips on file", str(len(trips)), "Connected travel records")
    return _card("travel", "Weather at destination", temperature_text(first), card_detail(first))


def _simple_domain_cards(kind: str, source: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Create a count-only card for a ready domain summary; never infer amounts or medical meaning."""
    if not source or source.get("state") != "ready":
        return []
    if kind == "travel":
        count = len(source.get("quotes", [])) + len(source.get("unread", []))
        label = "Travel items"
        if not count:
            return []  # "0 travel items" beside a planned trip is not true of the owner's travel
    else:
        count = int(source.get("reading_count", 0))
        label = "Health readings"
    return [_card(kind, label, str(count), "Available in the connected source")]


def facts(cards: Sequence[Mapping[str, str]]) -> list[str]:
    """Numbered, content-minimal facts for wording; omit file names, senders and private identifiers."""
    return [f"{index}|{card['kind']}|{card['title']}|{card['value']}|{card['detail']}" for index, card in enumerate(cards, 1)]


def spending_split(items: Sequence[Tx], today: date) -> tuple[str, Decimal, Decimal]:
    """Return today's expenses and the mean daily expense over the preceding fixed window, in one currency."""
    today_key = today.isoformat()
    start_key = (today - timedelta(days=SPENDING_WINDOW)).isoformat()
    # only the days that are summed: an old expense in another currency must not take today's figure away for good
    expenses = [item for item in items if item.kind == "expense" and start_key <= item.day <= today_key]
    currencies = {item.currency for item in expenses}
    if len(currencies) > 1:
        raise CalcError("mixed_currency")
    currency = next(iter(currencies), items[0].currency if items else "EUR")
    spent_today = total([item for item in expenses if item.day == today_key])
    prior = total([item for item in expenses if item.day < today_key])
    usual = (prior / Decimal(SPENDING_WINDOW)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return currency, spent_today, usual


def apply_wording(cards: Sequence[dict[str, str]], reply: str, exact: Sequence[Mapping[str, str]] = ()) -> list[dict[str, str]]:
    """Accept only safe title/detail rewrites; retain every computed field and fallback on malformed output."""
    updated = [dict(card) for card in cards]
    by_number: dict[int, tuple[str, str]] = {}
    for line in reply.splitlines():
        parts = line.split("|", 2)
        if len(parts) != WORDING_PARTS or not parts[0].strip().isdigit():
            continue
        index = int(parts[0].strip()) - 1
        title, detail = parts[1].strip(), parts[2].strip()
        if not 0 <= index < len(cards) or cards[index] in exact:  # a finding is a fact: its words stay the code's
            continue
        if (
            not title
            or not detail
            or _words(title) > MAX_WORDS
            or _words(detail) > MAX_WORDS
            or FILE_LIKE.search(title)
            or FILE_LIKE.search(detail)
            or URL_LIKE.search(title)
            or URL_LIKE.search(detail)
            or _numbers(title + " " + detail) - _numbers(" ".join((cards[index]["value"], cards[index]["title"], cards[index]["detail"])))
        ):
            continue
        by_number[index] = (title, detail)
    for index, (title, detail) in by_number.items():
        updated[index]["title"] = title
        updated[index]["detail"] = detail
    return updated
