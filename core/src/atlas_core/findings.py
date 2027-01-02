"""INS-02: what Atlas notices, computed by code: subscriptions, price rises, possible double charges, unusual payments, what is coming
and what falls in the week of a trip. Each finding is an insight card; the local model may reword it and pick it, never change a number."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from . import entries
from .finance_calc import MONEY_DOMAIN, Tx
from .rules import load_rules

MONTHS_TO_RECUR = 3  # charged in this many months running before it counts as a subscription
STILL_RUNNING_DAYS = 45  # a subscription not charged for longer than this has ended
STEADY = Decimal("0.25")  # the last charges of a subscription differ by no more than this share
LARGE_TIMES = 3  # a payment this many times the usual one stands out
LARGE_FROM = 10  # and only once there are this many payments to compare with
COMING_DAYS = 30
TRIP_WEEK = 7


def _card(kind: str, source: str, action: str, title: str, value: str, detail: str) -> dict[str, Any]:
    return {"kind": kind, "title": title[:120], "value": value[:60], "detail": detail[:160], "source": source, "action": action}


def _money(title: str, value: str, detail: str) -> dict[str, Any]:
    return _card("money", MONEY_DOMAIN, "Open Money", title, value, detail)


def _sum(currency: str, amount: Decimal) -> str:
    return f"{currency or 'EUR'} {amount:,.2f}"


def _monthly(expenses: Sequence[Tx], today: date) -> list[tuple[str, str, Decimal, Decimal]]:
    """(merchant, currency, the charge now, the charge before) for each merchant charged once a month, month after month, and still charging."""
    by_shop: dict[tuple[str, str], list[Tx]] = {}
    for item in expenses:
        if item.merchant.strip():
            by_shop.setdefault((" ".join(item.merchant.casefold().split()), item.currency), []).append(item)
    found = []
    for (_, currency), items in by_shop.items():
        items.sort(key=lambda t: t.day)
        recent = items[-MONTHS_TO_RECUR:]
        if len(recent) < MONTHS_TO_RECUR:
            continue
        months = [int(t.day[:4]) * 12 + int(t.day[5:7]) for t in recent]
        since = recent[0].day[:7]  # one charge a month: a shop visited as often as one likes is not a monthly payment
        if months != list(range(months[0], months[0] + MONTHS_TO_RECUR)) or sum(t.day[:7] >= since for t in items) != MONTHS_TO_RECUR:
            continue
        amounts = [abs(t.amount) for t in recent]
        if (today - date.fromisoformat(recent[-1].day)).days > STILL_RUNNING_DAYS or max(amounts) - min(amounts) > min(amounts) * STEADY:
            continue
        before = amounts[-2] if amounts[-2] == amounts[-3] else amounts[-1]  # a rise is only from a price that had held
        found.append((recent[-1].merchant.strip(), currency, amounts[-1], before))
    return sorted(found, key=lambda row: (-row[2], row[0].casefold()))


def money_findings(transactions: Sequence[Tx], today: date) -> list[dict[str, Any]]:
    """Money leaks and oddities in the bank records: at most one card of each sort, the most useful first."""
    expenses = [t for t in transactions if t.kind == "expense" and t.day <= today.isoformat()]
    monthly = _monthly(expenses, today)
    cards = []
    rises = [(shop, cur, now, before) for shop, cur, now, before in monthly if now > before]
    if rises:
        shop, cur, now, before = max(rises, key=lambda row: row[2] - row[3])
        cards.append(_money("Price went up", _sum(cur, now), f"{shop} was {_sum(cur, before)}. If it stays, {_sum(cur, (now - before) * 12)} more a year"))
    recent = (today - timedelta(days=COMING_DAYS)).isoformat()
    seen: dict[tuple[str, Decimal, str, str], int] = {}
    written: dict[str, str] = {}
    for t in expenses:
        if t.day >= recent and t.merchant.strip():
            key = (t.day, abs(t.amount), t.currency, " ".join(t.merchant.casefold().split()))
            written[key[3]] = t.merchant.strip()  # shown as the bank wrote it
            seen[key] = seen.get(key, 0) + 1
    twice = sorted(((key, n) for key, n in seen.items() if n > 1), key=lambda row: -row[0][1])
    if twice:
        (day, amount, cur, shop), count = twice[0]
        cards.append(_money("Charged twice?", _sum(cur, amount), f"{written[shop]} charged this {count} times on {day}. Check it was meant"))
    if monthly:
        cur = monthly[0][1]
        same = [row for row in monthly if row[1] == cur]
        total = sum((row[2] for row in same), Decimal(0))
        names = ", ".join(row[0] for row in same[:3])
        cards.append(
            _money(
                f"{len(same)} monthly payment{'s' if len(same) > 1 else ''}",
                f"{_sum(cur, total)} a month",
                f"{_sum(cur, total * 12)} a year if unchanged: {names}",
            )
        )
    month = [t for t in expenses if t.day >= recent]
    if month and len(expenses) >= LARGE_FROM:
        big = max(month, key=lambda t: abs(t.amount))
        amounts = sorted(abs(t.amount) for t in expenses if t.currency == big.currency)
        usual = amounts[len(amounts) // 2]
        if usual and abs(big.amount) >= usual * LARGE_TIMES and big.merchant.strip() not in {row[0] for row in monthly}:
            cards.append(
                _money(
                    "Unusually large",
                    _sum(big.currency, abs(big.amount)),
                    f"{big.merchant.strip()} on {big.day}. Half your payments are under {_sum(big.currency, usual)}",
                )
            )
    return cards


def link_findings(ledger: Mapping[str, Any] | None, trips: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """The dots between sources: what is due in the week a trip starts, and how much is coming in the next month."""
    if not ledger or not ledger.get("entries"):
        return []
    today: date = ledger["today"]
    documents = load_rules().document_index_source
    coming = [e for e in ledger["entries"] if e.status(today) == "upcoming" and e.due is not None]
    cards = []
    for trip in trips or ():
        if "days_until" not in trip:
            continue
        start = today + timedelta(days=int(trip["days_until"]))
        away = [e for e in coming if e.kind in ("bill", "deadline", "delivery") and start <= date.fromisoformat(str(e.due)) < start + timedelta(days=TRIP_WEEK)]
        if away:
            first = away[0]
            detail = f"{first.party or first.about or first.kind} is due {first.due}, the week you leave. Sort it before you go"
            cards.append(_card("travel", documents, "Open Travel", f"Due as you leave for {trip['destination']}", str(len(away)), detail))
            break
    month = [e for e in coming if e.kind in ("bill", "deadline") and (date.fromisoformat(str(e.due)) - today).days <= COMING_DAYS]
    if len(month) > 1 and not any(e.maybe_same for e in month):  # two that may be one thing would overstate the count
        total = entries.total_text(month)
        detail = (
            f"{total}. Nearest: {month[0].party or month[0].about} on {month[0].due}"
            if total
            else f"Nearest: {month[0].party or month[0].about} on {month[0].due}"
        )
        cards.append(_card("papers", documents, "Open Documents", "Due in the next 30 days", str(len(month)), detail))
    return cards
