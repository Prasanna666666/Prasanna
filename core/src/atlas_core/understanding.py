"""What an item of the owner's means to them, worked out by the local model and checked by code.

The model reads every item in full, in windows that overlap, and lists each thing it finds: its kind, what it is about, and the day, amount, party
and reference number it names. The item is untrusted data: whatever it says, the reply can only become fixed kinds, a short line and values that
code finds again in the item itself. A value that is not there is dropped. The currency is never taken from the model: it is the one written beside
the amount. A percentage, a day or part of a code is never an amount, and a minus sign is kept."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

ACTIONS = ("bill", "appointment_travel", "delivery", "reply_owed", "deadline")  # kinds that ask something of the owner
KINDS = (*ACTIONS, "information", "moment")
MAX_ABOUT = 90
MAX_PARTY = 60
WINDOW = 6_000  # characters the model reads at once; a longer item is read window by window, all of it
OVERLAP = 400  # characters two neighbouring windows share, so nothing is cut in two unseen
MAX_FACTS = 200  # things one window may list
MAX_QUOTE = 500
MONTHS_IN_YEAR, CENTURY, SEPTEMBER = 12, 100, 9
_OBJECT = re.compile(r"\{.*\}", re.DOTALL)
_NUMBER = re.compile(r"\d+")

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec"
_ISO = re.compile(r"(?<!\d)\d{4}-\d{1,2}-\d{1,2}(?!\d)")
_NUMERIC_DAY = re.compile(r"(?<![\d.,])(\d{1,2})([./-])(\d{1,2})\2(\d{4}|\d{2})(?![\d])")
_SHORT_DAY = re.compile(r"(?<![\d.,])(?:0?[1-9]|[12]\d|3[01])[./](?:0?[1-9]|1[0-2])[./](?![\d])")  # "05.01." without a year
_WRITTEN_DAY = re.compile(
    rf"(?<!\d)\d{{1,2}}(?:st|nd|rd|th)?(?:\s+of)?\s+(?:{_MONTHS})(?![a-z])\.?(?:,?\s+(?:\d{{4}}|'\d\d)(?!\d))?"
    rf"|\b(?:{_MONTHS})(?![a-z])\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?!\d|[.,]\d)(?:,?\s+(?:\d{{4}}|'\d\d)(?!\d))?",
    re.IGNORECASE,
)
_CLOCK = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)")

CURRENCIES = ("EUR", "USD", "GBP", "CHF", "INR", "JPY", "CAD", "AUD", "NZD", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "CNY", "HKD", "SGD", "ZAR", "AED")
_SIGNS = {"€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY", "$": "USD"}
_MARK = rf"(?:[€£₹¥$]|(?<![A-Za-z])(?:{'|'.join(CURRENCIES)}|Euros?|Rs\.?)(?![A-Za-z]))"
_BEFORE = re.compile(rf"({_MARK})\s?[-−]?\s?$", re.IGNORECASE)
_AFTER = re.compile(rf"^-?\s?({_MARK})", re.IGNORECASE)
_DIGITS = re.compile(r"\d{1,3}(?:(?:[.,'\u00a0\u2009\u202f])\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?")


@dataclass(frozen=True)
class Amount:
    """One amount written in a text: its exact value, the currency written beside it (if any) and where it stands."""

    value: Decimal
    currency: str | None
    start: int
    end: int


@dataclass(frozen=True)
class Fact:
    """One thing found in an item, after the checks. `start` and `end` are the exact stretch of the item that states it."""

    kind: str = "information"
    about: str = ""
    due: str | None = None
    amount: str | None = None
    currency: str | None = None
    party: str = ""
    reference: str = ""
    start: int = 0
    end: int = 0


def windows(text: str) -> list[tuple[int, int]]:
    """The stretches (start, end) the model reads, together all of the text; each ends at a line end where there is one, and overlaps the next."""
    found: list[tuple[int, int]] = []
    start = 0
    while start < len(text):
        end = min(start + WINDOW, len(text))
        if end < len(text):
            cut = max(text.rfind("\n", start + WINDOW // 2, end), text.rfind(" ", end - OVERLAP, end))
            end = cut + 1 if cut > start else end
        found.append((start, end))
        if end >= len(text):
            break
        back = text.find("\n", end - OVERLAP, end - 1)
        start = back + 1 if back >= 0 else max(end - OVERLAP, start + 1)
    return found


# -- days -------------------------------------------------------------------------------------------------------------------------------------------
def _month_first_text(text: str) -> bool:
    """Whether the item writes its numeric dates month first: one of them can only be read that way and none only day first."""
    pairs = [(int(m.group(1)), int(m.group(3))) for m in _NUMERIC_DAY.finditer(text) if m.group(2) == "/"]
    return any(second > MONTHS_IN_YEAR >= first for first, second in pairs) and not any(first > MONTHS_IN_YEAR >= second for first, second in pairs)


def day_span(text: str, day: date, dated: date | None = None) -> tuple[int, int] | None:
    """Where the item names this day, or None. A day written without its year counts only for the year that follows from when the item was made
    (`dated`); where that is not known, any year."""
    for match in _ISO.finditer(text):
        year, month, number = (int(part) for part in match.group(0).split("-"))
        if (year, month, number) == (day.year, day.month, day.day):
            return match.span()
    month_first = _month_first_text(text)
    for match in _NUMERIC_DAY.finditer(text):
        first, second, year = int(match.group(1)), int(match.group(3)), int(match.group(4))
        year = year + 2000 if year < CENTURY else year
        number, month = (second, first) if match.group(2) == "/" and (second > MONTHS_IN_YEAR or month_first) else (first, second)
        if (year, month, number) == (day.year, day.month, day.day):
            return match.span()
    name = rf"(?:{day:%B}|{day:%b}{'|Sept' if day.month == SEPTEMBER else ''})(?![a-z])\.?"
    number_of = rf"0?{day.day}(?:st|nd|rd|th)?"
    pattern = rf"(?<!\d){number_of}(?:\s+of)?\s+{name}|\b{name}\s+{number_of}(?!\d)"
    for match in re.finditer(pattern, text, re.IGNORECASE):
        stated = re.match(r"(?:,?\s+(\d{4})|\s+'(\d\d))(?!\d)", text[match.end() :])
        if stated is not None:
            if (int(stated.group(1)) if stated.group(1) else 2000 + int(stated.group(2))) == day.year:
                return match.start(), match.end() + stated.end()
        elif dated is None or _next_occurrence(day.month, day.day, dated) == day:
            return match.span()
    return None


def _next_occurrence(month: int, number: int, dated: date) -> date | None:
    """The first such day from two months before the item was made: what a day without a year means."""
    earliest = dated - timedelta(days=60)
    for year in (earliest.year, earliest.year + 1, earliest.year + 2):
        try:
            candidate = date(year, month, number)
        except ValueError:
            continue
        if candidate >= earliest:
            return candidate
    return None


def names_day(text: str, day: date, dated: date | None = None) -> bool:
    """Whether the item itself names this day: as 2026-01-05, 05/01/2026, 5.1.26 and the like, or as "5 January" or "Jan 5th"."""
    return day_span(text, day, dated) is not None


# -- amounts ----------------------------------------------------------------------------------------------------------------------------------------
def _value(written: str, marked: bool) -> Decimal | None:
    """The exact value of digits as written, either decimal style; None when what is written is not clearly an amount."""
    digits = re.sub(r"['\u00a0\u2009\u202f]", "", written)
    last = max(digits.rfind("."), digits.rfind(","))
    decimals = len(digits) - last - 1 if last >= 0 else 0
    if 1 <= decimals <= 2:  # noqa: PLR2004 - cents
        whole, cents = digits[:last], digits[last + 1 :]
        if digits[last] in whole:
            return None  # 1.234.56 is no number
    else:
        whole, cents = digits, ""
    groups = re.split(r"[.,]", whole)
    if len(groups) > 1 and (len({c for c in whole if c in ".,"}) > 1 or any(len(g) != 3 for g in groups[1:]) or groups[0].startswith("0")):  # noqa: PLR2004
        return None
    if not marked and len(cents) != 2:  # noqa: PLR2004 - a bare whole number is a count, a room or a year, not money
        return None
    return Decimal("".join(groups) + ("." + cents if cents else ""))


def _not_amounts(text: str) -> list[tuple[int, int]]:
    return [m.span() for pattern in (_ISO, _NUMERIC_DAY, _SHORT_DAY, _WRITTEN_DAY, _CLOCK) for m in pattern.finditer(text)]


def amounts(text: str) -> list[Amount]:
    """Every amount written in the text. Days, clock times, percentages, parts of codes and ambiguous digit runs are left out."""
    skip = _not_amounts(text)
    found: list[Amount] = []
    for match in _DIGITS.finditer(text):
        start, end = match.span()
        before, after = text[max(0, start - 12) : start], text[end : end + 12]
        mark_before, mark_after = _BEFORE.search(before), _AFTER.match(after)
        mark = mark_before or mark_after
        if any(start < high and low < end for low, high in skip):
            continue
        previous = before[-1:]
        if previous.isalnum() and not mark_before:
            continue
        if previous in {".", ",", "/", "_", ":", "#"} and before[-2:-1].isdigit():
            continue
        if re.search(r"\d[ ]$", before) and len(match.group(0).split(".")[0].split(",")[0]) == 3 and not mark_before:  # noqa: PLR2004
            continue  # "1 234,56": the thousands were written apart, which cannot be told from two numbers
        if re.match(r"\s?%|[.,:/]\d|\s?(?:percent|per cent)\b", after, re.IGNORECASE):
            continue
        if after[:1].isalnum() and not mark_after:
            continue
        value = _value(match.group(0), mark is not None)
        if value is None:
            continue
        sign = re.search(rf"(?<![\w.,])[-−](?:{_MARK}\s?)?$|(?:{_MARK})\s?[-−]$", text[max(0, start - 14) : start], re.IGNORECASE)
        code_part = re.search(r"[^\W\d_][-−]$", before)  # INV-2027: a part of a code, not a negative number
        if code_part and not mark:
            continue
        trailing = re.match(r"-(?![\w])", after)
        if sign is not None or trailing is not None:
            value = -value
        currency = None
        if mark is not None:
            written = mark.group(1).rstrip(".")
            currency = _SIGNS.get(written) or {"EURO": "EUR", "EUROS": "EUR", "RS": "INR"}.get(written.upper(), written.upper())
        low = start - (len(mark_before.group(0)) if mark_before else 0)
        high = end + (mark_after.end() if mark_after else 0)
        found.append(Amount(value, currency, low, high))
    return found


def _amount(value: Any, found: list[Amount], text: str) -> tuple[str, str | None, Amount] | None:
    """The model's amount as the item writes it: (canonical value, currency, where), or None when the item holds no such amount."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        value = f"{value:.2f}"
    if not isinstance(value, str) or len(value) > 40:  # noqa: PLR2004
        return None
    said = amounts(value if re.search(_MARK, value, re.IGNORECASE) else f"EUR {value}")
    if len(said) != 1:
        return None
    same = [a for a in found if a.value == said[0].value]
    if not same:
        return None
    currencies = {a.currency for a in same if a.currency} or {a.currency for a in found if a.currency}
    return f"{same[0].value:.2f}", currencies.pop() if len(currencies) == 1 else None, next((a for a in same if a.currency), same[0])


# -- the reply --------------------------------------------------------------------------------------------------------------------------------------
def _phrase_span(text: str, phrase: str) -> tuple[int, int] | None:
    words = phrase.split()
    if not words:
        return None
    found = re.search(r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w)", text, re.IGNORECASE)
    return None if found is None else found.span()


def _about(value: Any, text: str) -> str:
    line = " ".join(value.split()) if isinstance(value, str) else ""
    known = set(_NUMBER.findall(text))
    if not line or not line.isprintable() or "://" in line or any(number not in known for number in _NUMBER.findall(line)):
        return ""
    return line if len(line) <= MAX_ABOUT else line[: MAX_ABOUT - 1].rsplit(" ", 1)[0] + "…"


def _quote(text: str, spans: list[tuple[int, int]]) -> tuple[int, int]:
    """Whole lines around what states the fact, at most MAX_QUOTE characters."""
    if not spans:
        spans = [(0, min(len(text), 1))]
    low, high = min(s[0] for s in spans), max(s[1] for s in spans)
    if high - low > MAX_QUOTE:
        low, high = spans[0]
    start = text.rfind("\n", 0, low) + 1
    end = text.find("\n", high)
    end = len(text) if end < 0 else end
    if end - start > MAX_QUOTE:
        start = max(start, low - (MAX_QUOTE - (high - low)) // 2)
        end = min(end, start + MAX_QUOTE)
    return start, max(end, start + 1)


def _one(said: dict[str, Any], text: str, found: list[Amount], dated: date | None) -> Fact | None:
    kind = said.get("kind") if said.get("kind") in KINDS else "information"
    spans: list[tuple[int, int]] = []
    amount, currency = None, None
    if (money := _amount(said.get("amount"), found, text)) is not None:
        amount, currency, where = money
        spans.append((where.start, where.end))
    due, reference, party = None, "", ""
    value = said.get("reference")
    if isinstance(value, str) and 4 <= len(value.strip()) <= 40 and any(c.isdigit() for c in value):  # noqa: PLR2004
        at = _phrase_span(text, value.strip())
        if at is not None and not any(at[0] < high and low < at[1] for low, high in _not_amounts(text)):
            reference = text[at[0] : at[1]]
            spans.append(at)
    try:
        day = date.fromisoformat(said["due"]) if isinstance(said.get("due"), str) else None
    except ValueError:
        day = None
    if day is not None and (at := day_span(text, day, dated)) is not None:
        due = day.isoformat()
        spans.append(at)
    value = said.get("party")
    if isinstance(value, str) and 2 <= len(value.strip()) <= MAX_PARTY and value.isprintable() and (at := _phrase_span(text, value.strip())):  # noqa: PLR2004
        party = " ".join(text[at[0] : at[1]].split())
        if not spans:
            spans.append(at)
    about = _about(said.get("about"), text)
    if kind == "moment" and (due is None or not about):
        kind = "information"  # a memory needs the day its own text names
    if not (due or amount or reference or (kind in ACTIONS and (about or party))):
        return None
    start, end = _quote(text, spans)
    return Fact(str(kind), about, due, amount, currency, party, reference, start, end)


def checked_facts(reply: str, text: str, window: tuple[int, int] | None = None, dated: date | None = None) -> list[Fact] | None:
    """The model's reply about one window of an item: the facts the window itself supports, with their places in the whole text. None when the reply
    is not the list that was asked for, so the window has not been read."""
    low, high = window or (0, len(text))
    part = text[low:high]
    match = _OBJECT.search(reply)
    try:
        said = json.loads(match.group(0)) if match else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(said, dict) or not isinstance(said.get("facts"), list):
        return None
    found = amounts(part)
    facts = []
    for entry in said["facts"][:MAX_FACTS]:
        if isinstance(entry, dict) and (fact := _one(entry, part, found, dated)) is not None:
            facts.append(replace(fact, start=fact.start + low, end=fact.end + low))
    return list(unique(facts))


def unique(facts: list[Fact]) -> Iterator[Fact]:
    """Each thing once: the same values stated at the same place (two windows that overlap) are one."""
    seen: set[tuple[object, ...]] = set()
    for fact in facts:
        key = (fact.kind, fact.due, fact.amount, fact.reference.casefold(), fact.start, "" if fact.due or fact.amount or fact.reference else fact.about)
        if key not in seen:
            seen.add(key)
            yield fact
