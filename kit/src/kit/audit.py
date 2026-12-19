"""The check that a figure in an answer was really returned by a tool.

Figures are compared as exact signed decimals: no float, no rounding tolerance and no absolute value, so 1250.49 does not prove 1250.50 (or 1250.5, or 1,250), and -250.00 does not prove 250.00. A figure
a tool returned only in accounting brackets, `(250.00)`, proves the negative value and nothing else. Dates and years are ignored.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from decimal import Decimal

_MINUS = "-−"  # hyphen-minus and the Unicode minus sign
_SMALL = 3  # a bare integer of fewer digits is a count (3 payments, 30 days), not a figure
_GROUP_ONLY = "\u00a0\u202f\u2009'"  # no-break, narrow no-break and thin space, apostrophe: only ever thousands separators
# A numeric token: digits with any separators between them (a final full stop or comma is punctuation, not part of the number). Only an ASCII
# letter, digit or underscore before it makes it part of an identifier (ACME2041); a kana, kanji or other letter does not, since Japanese and
# Chinese write figures directly after words (支払総額は5800円).
_TOKEN = re.compile(rf"(?<![A-Za-z0-9_.,])(?P<open>\()?(?P<sign>[{_MINUS}])?(?P<num>\d(?:[\d.,{_GROUP_ONLY}]*\d)?)(?P<close>\))?")
_WESTERN = re.compile(r"\d{1,3}(?:G\d{3})+")
_INDIAN = re.compile(r"\d{1,2}(?:G\d{2})*G\d{3}")  # lakh and crore grouping: 4,52,000 and 1,23,45,678
_MONEY_SIGNS = "€₹$£¥円元₽"
_SIGNED_CURRENCY_PREFIX = re.compile(rf"(?<![\w\d])[-−][ 	\u00a0\u202f]*[{_MONEY_SIGNS}][ 	\u00a0\u202f]*\Z")
_BRACKETED_CURRENCY_PREFIX = re.compile(rf"\([ 	\u00a0\u202f]*[{_MONEY_SIGNS}][ 	\u00a0\u202f]*\Z")


def _ascii(text: str) -> str:
    """Every decimal digit as ASCII (full-width, Devanagari, Arabic-Indic ...), and the full-width comma, full stop and minus as their ASCII forms;
    one character for one, so nothing else moves."""
    wide = {"，": ",", "．": ".", "－": "-"}
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else wide.get(ch, ch) for ch in text)


def _readings(num: str) -> frozenset[Decimal] | None:
    """Every value the written number can validly stand for. The decimal separator, if any, is the last separator and occurs once; the other
    separators are one grouping character in Western threes or Indian lakh/crore groups. 480,00 reads only as 480.00, 1.234,5 only as 1234.5,
    4,52,000 only as 452000; 1,250 reads as 1250 or 1.25. None when no reading is valid (a version number, a malformed figure)."""
    seps = [ch for ch in num if not ch.isdigit()]
    if not seps:
        return frozenset({Decimal(num)})
    values: set[Decimal] = set()
    for point in (".", ",", None):
        whole, frac = num, ""
        if point is not None:
            if seps.count(point) != 1 or seps[-1] != point:
                continue
            whole, frac = num.rsplit(point, 1)
        group = {ch for ch in whole if not ch.isdigit()}
        if len(group) > 1 or group == {point}:
            continue
        if group:
            shape = re.sub(r"[^\d]", "G", whole)
            if not (_WESTERN.fullmatch(shape) or _INDIAN.fullmatch(shape)):
                continue
        values.add(Decimal(re.sub(r"[^\d]", "", whole) + ("." + frac if frac else "")))
    return frozenset(values) or None


def exact_figure_value(written: str) -> Decimal | None:
    """Parse an unambiguous exact amount; do not guess a locale for an ambiguous separator."""
    text = _ascii(written).replace("−", "-")
    if not re.fullmatch(rf"[+-]?\d(?:[\d.,{_GROUP_ONLY}]*\d)?", text):
        return None
    readings = _readings(text.lstrip("+-"))
    if readings is None or len(readings) != 1:
        return None
    value = next(iter(readings))
    return value.copy_negate() if text.startswith("-") else value


def _tokens(text: str, brackets: bool) -> list[tuple[str, frozenset[Decimal] | None, int, int]]:
    """(the number as written, its signed readings, start, end) for every numeric token. `brackets`: an accounting bracket, (250.00), means negative."""
    out = []
    for m in _TOKEN.finditer(text):
        num = m.group("num")
        prefix = text[max(0, m.start("num") - 24) : m.start("num")]
        wrapped = m.group("open") or _BRACKETED_CURRENCY_PREFIX.search(prefix)
        negative = bool(m.group("sign") or _SIGNED_CURRENCY_PREFIX.search(prefix) or (brackets and wrapped and m.group("close")))
        readings = _readings(num)
        signed = None if readings is None else frozenset(v.copy_negate() if negative else v for v in readings)
        out.append((("-" if negative else "") + num, signed, m.start("num"), m.end("num")))
    return out


_YEAR = re.compile(r"(?:19|20)\d{2}")
_DOTTED_DATE = re.compile(r"\d{1,2}[.]\d{1,2}[.](?:19|20)\d{2}")
# A currency next to a bare 19xx/20xx makes it an amount, not a year (€2026, 2026 euro, ₹2026, 2026円).
_ISO_DATE_TAIL = re.compile(r"-[01][0-9]-[0-3][0-9](?![0-9])")
_NEAR = 12


def _has_currency(text: str, start: int, end: int) -> bool:
    return bool(_PREFIX_MONEY.search(text[max(0, start - _NEAR) : start]) or _SUFFIX_MONEY.match(text[end:]))


def _is_date(written: str, text: str, start: int, end: int) -> bool:
    """A calendar year or date, judged on the whole token: a bare 19xx/20xx with no currency beside it, or a dotted day.month.year. A token with a
    decimal or grouping part (2026.50, 2.026,50) is an amount and is always checked."""
    if _DOTTED_DATE.fullmatch(written):
        return True
    if not _YEAR.fullmatch(written):
        return False
    return bool(_ISO_DATE_TAIL.match(text, end)) or not _has_currency(text, start, end)


def unproven_figures(reply: str, tool_outputs: list[str]) -> list[float]:
    """Figures in the agent's reply (amounts with decimals or thousands, and any number of 3+ digits) that no tool returned, exactly and with the same sign. Dates and years are ignored.
    A figure is proven only by a tool figure with exactly the same set of readings, so a decimal comma is never dropped (480,99 is not proven by
    480,00) and an ambiguous 1,250 is proven by 1,250 but not by 1.25 or 1250 alone. Empty if the agent used no tool: it then states no data of yours."""
    if not tool_outputs:
        return []
    proven = _proven_figures(tool_outputs)
    return sorted({float(_first(written, readings)) for written, readings in _reply_figures(reply) if _identity(written, readings) not in proven})


def supported_figure_labels(reply: str, evidence: str) -> list[str]:
    """The numeric labels supported by this passage, using exactly the answer check's classification and sign."""
    proven = _proven_figures([evidence])
    return list(dict.fromkeys(written for written, readings in _reply_figures(reply) if _identity(written, readings) in proven))


def _identity(written: str, readings: frozenset[Decimal] | None) -> str | frozenset[Decimal]:
    return readings if readings is not None else written


def _proven_figures(outputs: list[str]) -> set[str | frozenset[Decimal]]:
    return {_identity(written, readings) for out in outputs for written, readings, _s, _e in _tokens(_ascii(out), brackets=True)}


def _reply_figures(reply: str) -> Iterator[tuple[str, frozenset[Decimal] | None]]:
    text = _ascii(reply)
    for written, readings, start, end in _tokens(text, brackets=False):
        digits = sum(ch.isdigit() for ch in written)
        if digits < _SMALL and written.lstrip("-").isdigit() and not _has_currency(text, start, end):
            continue  # a small count is not a figure, but even a small currency amount is
        if _is_date(written.lstrip("-"), text, start, end):
            continue
        yield written, readings


def _first(written: str, readings: frozenset[Decimal] | None) -> Decimal:
    """The reading reported for an unproven figure: the value without a decimal comma when there is one (1,250 is reported as 1250.0)."""
    if readings is None:
        return Decimal(("-" if written.startswith("-") else "") + re.sub(r"[^\d]", "", written))
    return max(readings, key=abs)


# Recognize only explicit conventional forms. Bare dollar/yen/pound signs do not prove an ISO currency.
_MONEY_MARKS = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "евро": "EUR",
    "₹": "INR",
    "inr": "INR",
    "rupee": "INR",
    "rupees": "INR",
    "रुपये": "INR",
    "$": "$",
    "usd": "USD",
    "dollar": "$",
    "dollars": "$",
    "£": "£",
    "gbp": "GBP",
    "pound": "£",
    "pounds": "£",
    "¥": "¥",
    "jpy": "JPY",
    "円": "JPY",
    "yen": "JPY",
    "元": "元",
    "cny": "CNY",
    "chf": "CHF",
    "cad": "CAD",
    "aud": "AUD",
    "bhd": "BHD",
    "jod": "JOD",
    "kwd": "KWD",
    "omr": "OMR",
    "tnd": "TND",
    "₽": "RUB",
    "rub": "RUB",
    "руб": "RUB",
    "рублей": "RUB",
}
EXPLICIT_MONEY_CODES = frozenset(mark.lower() for mark in _MONEY_MARKS.values() if re.fullmatch(r"[A-Z]{3}", mark))
_SYMBOL_SCOPE = {"$": {"$", "USD", "CAD", "AUD"}, "£": {"£", "GBP"}, "¥": {"¥", "JPY", "CNY"}, "元": {"元", "CNY"}}
_UNIT_MARKS = frozenset(
    {"%", "kg", "g", "mg", "lb", "oz", "km", "m", "cm", "mm", "kWh", "Wh", "MWh", "W", "kW", "MW", "mW", "GB", "MB", "GiB", "MiB", "°C", "°F", "m²", "m³"}
)
_CURRENCY_WORDS = "|".join(sorted((re.escape(mark) for mark in _MONEY_MARKS if mark not in _MONEY_SIGNS), key=len, reverse=True))
_PREFIX_MONEY = re.compile(rf"([{_MONEY_SIGNS}]|\b(?:{_CURRENCY_WORDS})\b)[ \t\u00a0\u202f]*(?:[-−+]|\()?[ \t\u00a0\u202f]*\Z", re.IGNORECASE)
_SUFFIX_MONEY = re.compile(rf"^[ \t\u00a0\u202f]*\)?[ \t\u00a0\u202f]*([{_MONEY_SIGNS}]|(?:{_CURRENCY_WORDS})(?![\w/]))", re.IGNORECASE)
_SUFFIX_UNIT = re.compile(r"^[ \t\u00a0\u202f]*(%|°[CF]|[^\W\d_]+[²³]?)(?![\w/])")


def _figure_mark(text: str, start: int, end: int) -> str | None:
    prefix = _PREFIX_MONEY.search(text[max(0, start - 24) : start])
    suffix = _SUFFIX_MONEY.match(text[end:])
    if prefix or suffix:
        left = _MONEY_MARKS[prefix[1].casefold()] if prefix else None
        right = _MONEY_MARKS[suffix[1].casefold()] if suffix else None
        if left is None or right is None or left == right:
            return left or right
        if right in _SYMBOL_SCOPE.get(left, ()):
            return right
        if left in _SYMBOL_SCOPE.get(right, ()):
            return left
        return "contradictory_denomination"
    unit = _SUFFIX_UNIT.match(text[end:])
    return unit[1] if unit and unit[1] in _UNIT_MARKS else None


def _marked_tokens(text: str, *, accounting: bool) -> Iterator[tuple[str, frozenset[Decimal] | None, str]]:
    text = _ascii(text)
    for written, readings, start, end in _tokens(text, brackets=accounting):
        mark = _figure_mark(text, start, end)
        if mark is not None:
            yield written, readings, mark


def unproven_marked_figures(reply: str, passages: list[str]) -> list[float]:
    """Additional evidence check for explicit currencies and units; matching the figure alone proves neither.

    No unit conversion, FX, rounding, implicit locale, or cross-passage pairing. Ambiguous symbols
    cannot prove a specific code. The returned number is for the existing explanation, not evidence.
    """
    proven = {(_identity(raw, readings), mark) for passage in passages for raw, readings, mark in _marked_tokens(passage, accounting=True)}
    return sorted(
        {
            float(_first(raw, readings))
            for raw, readings, mark in _marked_tokens(reply, accounting=False)
            if mark == "contradictory_denomination" or (_identity(raw, readings), mark) not in proven
        }
    )
