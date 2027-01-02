"""INS-02: what Atlas notices. The code works out many true statements about the owner's money, health, trips, photos and documents, and the
links between them; the local model chooses the ones worth telling (service.py). It never words or changes one, so every fact stays exact."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import entries
from .finance_calc import MONEY_DOMAIN, Tx
from .health_calc import HEALTH_DOMAIN
from .records import Record
from .rules import load_rules

MONTHS_TO_RECUR = 3  # charged in this many months running before it counts as a subscription
STILL_RUNNING_DAYS = 45  # a subscription not charged for longer than this has ended
STEADY = Decimal("0.25")  # the last charges of a subscription differ by no more than this share
LARGE_TIMES = 3  # a payment this many times the usual one stands out
LARGE_FROM = 10  # and only once there are this many payments to compare with
COMING_DAYS = 30
TRIP_WEEK = 7
YEAR, SPAN = 365, 30  # days looked back for a habit, and for "the last month"
ENOUGH_DAYS, ENOUGH_WEEKS, ENOUGH_TRIP_DAYS = 10, 4, 2  # readings an average needs before it is stated
JUMP, JUMP_FROM = Decimal("1.25"), Decimal(50)  # a category has jumped when it is a quarter and at least this much above its usual month
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MOMENT = "moment"  # an entry the model marked as worth looking back on (understanding.py)
NEAR_DAYS = 3  # an anniversary counts within this many days
HOME_SOURCE = "notes"  # the policy source that holds the home and its energy use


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
    return cards + _habits(expenses, {row[0] for row in monthly}, today)


def _habits(expenses: Sequence[Tx], regular: set[str], today: date) -> list[dict[str, Any]]:
    """Where the money usually goes: the most visited shop, the dearest weekday, and a category well above its usual month."""
    since = (today - timedelta(days=YEAR)).isoformat()
    year = [t for t in expenses if t.day >= since and t.merchant.strip() not in regular]
    if len({t.currency for t in year}) != 1:
        return []  # sums are never added across currencies
    cur, cards = year[0].currency, []
    shops: dict[str, list[Tx]] = defaultdict(list)
    for t in year:
        if t.merchant.strip():
            shops[" ".join(t.merchant.casefold().split())].append(t)
    if shops:
        visits = max(shops.values(), key=len)
        if len(visits) >= ENOUGH_DAYS:
            spent = sum((abs(t.amount) for t in visits), Decimal(0))
            cards.append(_money("Where you pay most often", visits[-1].merchant.strip(), f"{len(visits)} payments in 12 months, {_sum(cur, spent)} in all"))
    days: dict[int, Decimal] = defaultdict(Decimal)
    for t in year:
        days[date.fromisoformat(t.day).weekday()] += abs(t.amount)
    if len(year) >= LARGE_FROM * 3 and len(days) > 1:
        top = max(days, key=lambda d: days[d])
        share = (days[top] * 100 / sum(days.values(), Decimal(0))).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        cards.append(
            _money(f"{WEEKDAYS[top]} is your spending day", f"{share}%", f"of 12 months of spending, {_sum(cur, days[top])}. Monthly payments not counted")
        )
    return cards + _jump(year, cur, today)


def _jump(year: Sequence[Tx], cur: str, today: date) -> list[dict[str, Any]]:
    """The category that rose most last month above the average of the three months before it."""
    last = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    months = [last]
    for _ in range(3):
        months.append((months[-1] - timedelta(days=1)).replace(day=1))
    names = [f"{m:%Y-%m}" for m in months]
    by: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for t in year:
        if t.category and t.day[:7] in names:
            by[t.category][t.day[:7]] += abs(t.amount)
    rises = []
    for category, sums in by.items():
        if any(name not in sums for name in names[1:]):
            continue
        usual = sum((sums[name] for name in names[1:]), Decimal(0)) / 3
        if sums[names[0]] >= usual * JUMP and sums[names[0]] - usual >= JUMP_FROM:
            rises.append((sums[names[0]] - usual, category, sums[names[0]], usual))
    if not rises:
        return []
    more, category, now, usual = max(rises)
    return [_money(f"{category.capitalize()} jumped", _sum(cur, now), f"in {last:%B}, {_sum(cur, more)} above the average of the three months before")]


def _daily(readings: Iterable[Record]) -> dict[tuple[str, str], dict[date, Decimal]]:
    """One measured value a day for each (measure, unit). A measure with two readings on one day is left out: which one counts is not known."""
    found: dict[tuple[str, str], dict[date, Decimal]] = defaultdict(dict)
    twice = set()
    for r in readings:
        if r.domain != HEALTH_DOMAIN or r.fields.get("basis") == "estimated":
            continue
        key, day = (str(r.fields["measure"]), str(r.fields["unit"])), date.fromisoformat(r.date[:10])
        if day in found[key]:
            twice.add(key)
        found[key][day] = Decimal(str(r.fields["value"]))
    return {key: days for key, days in found.items() if key not in twice}


def _mean(values: Sequence[Decimal]) -> Decimal:
    return sum(values, Decimal(0)) / len(values)


def _reading(value: Decimal, unit: str) -> str:
    """A rounded figure with its unit; a large one without decimals."""
    step = Decimal(1) if abs(value) >= 100 else Decimal("0.1")  # noqa: PLR2004
    figure = value.quantize(step, rounding=ROUND_HALF_UP)
    return f"{figure:,} {unit}"


def _name(measure: str) -> str:
    return measure.replace("_", " ").capitalize()


def _well(title: str, value: str, detail: str) -> dict[str, Any]:
    return _card("wellbeing", HEALTH_DOMAIN, "Open Health", title, value, detail)


def health_findings(readings: Iterable[Record], today: date) -> list[dict[str, Any]]:
    """What the readings show: the last 30 days against the 30 before, the weekday that stands out, and the highest day. No meaning is given."""
    changes, weekdays, peaks = [], [], []
    for (measure, unit), days in sorted(_daily(readings).items()):
        now = [v for d, v in days.items() if 0 <= (today - d).days < SPAN]
        before = [v for d, v in days.items() if SPAN <= (today - d).days < 2 * SPAN]
        if len(now) >= ENOUGH_DAYS and len(before) >= ENOUGH_DAYS and _mean(before):
            a, b = _mean(now), _mean(before)
            if _reading(a, unit) != _reading(b, unit):
                word = "Up" if a > b else "Down"
                text = f"{word} from {_reading(b, unit)} the 30 days before. Averages"
                changes.append((abs(a - b) / abs(b), _well(f"{_name(measure)}, last 30 days", _reading(a, unit), text)))
        recent = {d: v for d, v in days.items() if 0 <= (today - d).days < 3 * SPAN}
        week: dict[int, list[Decimal]] = defaultdict(list)
        for d, v in recent.items():
            week[d.weekday()].append(v)
        full = {d: _mean(v) for d, v in week.items() if len(v) >= ENOUGH_WEEKS}
        if len(full) == len(WEEKDAYS):
            high, low = max(full, key=lambda d: full[d]), min(full, key=lambda d: full[d])
            text = f"Your average {WEEKDAYS[high]}, the highest of the week. Lowest: {WEEKDAYS[low]}, {_reading(full[low], unit)}"
            if full[low]:
                weekdays.append(((full[high] - full[low]) / abs(full[low]), _well(f"{_name(measure)} on {WEEKDAYS[high]}s", _reading(full[high], unit), text)))
        if len(recent) >= SPAN:
            top = max(recent, key=lambda d: (recent[d], d))
            usual = _mean(list(recent.values()))
            share = (recent[top] - usual) / (abs(usual) or Decimal(1))
            peaks.append((share, _well(f"Highest {_name(measure).lower()} in 90 days", _reading(recent[top], unit), f"On {WEEKDAYS[top.weekday()]} {top}")))
    return [card for group in (changes, weekdays, peaks) for _, card in sorted(group, key=lambda row: -row[0])[:2]]


def _taken(trips: Sequence[Mapping[str, Any]], today: date) -> list[tuple[str, date, date]]:
    """The trips that happened and have both days, newest first: (place, first day, last day)."""
    found = []
    for trip in trips:
        try:
            first, last = date.fromisoformat(str(trip.get("starts"))[:10]), date.fromisoformat(str(trip.get("ends"))[:10])
        except ValueError:
            continue
        if trip.get("journey_status") == "visited" and trip.get("destination") and first <= last <= today:
            found.append((str(trip["destination"]), first, last))
    return sorted(found, key=lambda row: row[1], reverse=True)


def trip_findings(trips: Sequence[Mapping[str, Any]], today: date, transactions: Sequence[Tx] = (), readings: Iterable[Record] = ()) -> list[dict[str, Any]]:
    """What the trips show beside the money and the health readings of the same days."""
    taken = _taken(trips, today)
    regular = {row[0] for row in _monthly([t for t in transactions if t.kind == "expense"], today)}
    daily = _daily(readings)
    cards = []
    for place, first, last in taken:
        paid = [t for t in transactions if t.kind == "expense" and first.isoformat() <= t.day <= last.isoformat() and t.merchant.strip() not in regular]
        if paid and len({t.currency for t in paid}) == 1:
            total = sum((abs(t.amount) for t in paid), Decimal(0))
            text = f"Paid from {first} to {last}, {len(paid)} payments. Monthly payments not counted"
            cards.append(_card("travel", MONEY_DOMAIN, "Open Travel", f"What {place} cost", _sum(paid[0].currency, total), text))
            break
    links = []
    for place, first, last in taken[:3]:
        for (measure, unit), days in daily.items():
            away = [v for d, v in days.items() if first <= d <= last]
            home = [v for d, v in days.items() if 0 < (first - d).days <= SPAN]
            if len(away) >= ENOUGH_TRIP_DAYS and len(home) >= ENOUGH_DAYS and _mean(home) and _reading(_mean(away), unit) != _reading(_mean(home), unit):
                text = f"Your average day there. The 30 days before you left: {_reading(_mean(home), unit)}"
                card = _card("travel", HEALTH_DOMAIN, "Open Travel", f"{_name(measure)} in {place}", _reading(_mean(away), unit), text)
                links.append((abs(_mean(away) - _mean(home)) / abs(_mean(home)), card))
    return cards + [card for _, card in sorted(links, key=lambda row: -row[0])[:2]]


def photo_findings(timeline: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What the photo library shows as a whole: its busiest month, the place with the most photos, the busiest days, and what is in most of them."""
    if not timeline or timeline.get("state") != "metadata_snapshot" or timeline.get("input_capped"):
        return []  # a part of the library proves nothing about all of it
    source = str(load_rules().photo_timeline_source)

    def card(title: str, value: str, detail: str) -> dict[str, Any]:
        return _card("photos", source, "Open Photos", title, value, detail)

    cards = []
    months = [m for m in timeline.get("months", []) if re.fullmatch(r"\d{4}-\d{2}", str(m["month"])) and m["photos"]]
    if len(months) > 1:
        top = max(months, key=lambda m: (m["photos"], m["month"]))
        cards.append(card("Your busiest month", f"{date.fromisoformat(top['month'] + '-01'):%B %Y}", f"{top['photos']} photos"))
    places = [p for p in timeline.get("places", []) if p.get("label")]
    if places:
        top = max(places, key=lambda p: int(p["photos"]))
        cards.append(
            card(
                f"Most photographed: {top['label']}",
                f"{int(top['photos'])} photos",
                f"Out of {len(places)} places" if len(places) > 1 else "The only place found",
            )
        )
    shown = [(str(thing), int(count)) for thing, count in timeline.get("shown", [])]
    if shown:
        thing, count = shown[0]
        cards.append(card(f"You photograph this most: {thing}", f"{count} photos", "As the photo reader on this computer sees them"))
    return cards


def energy_findings(report: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What the meter shows: the last 7 days against the 7 before, the highest day, and the weekday that uses most. Only with no gap in the
    readings: a day with missing hours would look like a saving."""
    summary = (report or {}).get("summary") or {}
    if summary.get("missing_seconds"):
        return []
    days = {date.fromisoformat(row["day"]): Decimal(row["energy_wh"]) / 1000 for row in summary.get("measured_days", [])}
    if not days:
        return []

    def card(title: str, value: Decimal, detail: str) -> dict[str, Any]:
        return _card("energy", HOME_SOURCE, "Open Home", title, _reading(value, "kWh"), detail)

    cards, end = [], max(days)
    weeks = [[days.get(end - timedelta(days=n + start)) for n in range(7)] for start in (0, 7)]
    if all(value is not None for week in weeks for value in week):
        now, before = (sum((value for value in week if value is not None), Decimal(0)) for week in weeks)
        if _reading(now, "kWh") != _reading(before, "kWh"):
            word = "Up" if now > before else "Down"
            cards.append(card("Energy, last 7 days", now, f"{word} from {_reading(before, 'kWh')} the 7 days before. Measured"))
    if len(days) >= ENOUGH_DAYS:
        top = max(days, key=lambda day: (days[day], day))
        usual = sorted(days.values())[len(days) // 2]
        if days[top] > usual:
            cards.append(
                card(f"Highest day of {len(days)}", days[top], f"On {WEEKDAYS[top.weekday()]} {top}. Half your days are under {_reading(usual, 'kWh')}")
            )
    week: dict[int, list[Decimal]] = defaultdict(list)
    for day, value in days.items():
        week[day.weekday()].append(value)
    full = {number: _mean(values) for number, values in week.items() if len(values) >= ENOUGH_WEEKS}
    if len(full) == len(WEEKDAYS):
        high, low = max(full, key=lambda n: full[n]), min(full, key=lambda n: full[n])
        if full[high] > full[low]:
            text = f"Your average {WEEKDAYS[high]}, the most of the week. Least: {WEEKDAYS[low]}, {_reading(full[low], 'kWh')}"
            cards.append(card(f"Energy on {WEEKDAYS[high]}s", full[high], text))
    return cards


def _in_year(day: date, year: int) -> date:
    return day.replace(year=year, day=28 if (day.month, day.day) == (2, 29) else day.day)


def memories(ledger: Mapping[str, Any] | None, *, always: bool = False) -> list[dict[str, Any]]:
    """Moments the model found worth looking back on, each on the day its own document names. With `always`, one is shown without an anniversary."""
    if not ledger:
        return []
    today: date = ledger["today"]
    found = []
    for entry in ledger.get("entries", []):
        if entry.kind != MOMENT or entry.due is None or not (entry.about or entry.party):
            continue
        day = date.fromisoformat(entry.due)
        years, gap = min(
            ((year - day.year, abs((_in_year(day, year) - today).days)) for year in (today.year - 1, today.year, today.year + 1)), key=lambda row: row[1]
        )  # the nearest anniversary, which may fall on the other side of New Year
        near = years > 0 and gap <= NEAR_DAYS
        if day < today and (always or near):
            ago = f"{years} year{'s' if years > 1 else ''} ago{'' if gap == 0 else ' this week'}" if near else f"{day.day} {day:%B %Y}"
            text = f"{day.day} {day:%B %Y}, from {entries.sources_text(entry)}"
            found.append(
                (not near, gap if near else 0, _card("papers", load_rules().document_index_source, "Open Documents", entry.about or entry.party, ago, text))
            )
    return [card for _, _, card in sorted(found, key=lambda row: row[:2])[:2]]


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
