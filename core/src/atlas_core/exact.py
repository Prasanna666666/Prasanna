"""Exact numbers, units and dates, computed by code and never by a model (a product principle: INTELLIGENCE_AND_PERFORMANCE.md, G-021 context).

Arithmetic is done on exact rationals (`Fraction`) with a hand-written parser: no `eval`, no floats, bounded input, bounded exponents. A division that is not a terminating decimal is
reported as such (the exact fraction plus a labelled rounded form) and is never silently rounded. Dates are ISO calendar dates only; month arithmetic that has to clamp to the end of a
month says so. Unit conversion uses a fixed table of exact ratios and refuses unknown units and mixed dimensions.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from fractions import Fraction

MAX_EXPR = 200
MAX_EXPONENT = 64
MONTHS = 12
MAX_BITS = 1400  # of numerator plus denominator (about 420 digits), so a hostile expression cannot grow a number without bound
DISPLAY_DIGITS = 6
THOUSANDS_GROUP = 3
INDIAN_INNER_GROUP = 2
_TOKEN = re.compile(r"\s*(?:(\d[\d.,]*|[.,]\d+)|(\*\*|[-+*/()^]))")


class ExactError(ValueError):
    """Anything that cannot be computed exactly: syntax, size, division by zero, unknown unit, bad date. The text is a short code, never an echo of the input."""


def _scaled_decimal(value: int, places: int) -> str:
    if places == 0:
        return str(value)
    digits = str(abs(value)).rjust(places + 1, "0")
    whole, fraction = digits[:-places], digits[-places:].rstrip("0")
    sign = "-" if value < 0 else ""
    return sign + whole + ("." + fraction if fraction else "")


@dataclass(frozen=True)
class Number:
    """An exact number: its fraction value, with a method to show it as an exact decimal when it has one."""

    value: Fraction

    @property
    def exact_decimal(self) -> str | None:
        """The value as a terminating decimal, or None when it has no finite decimal form (1/3)."""
        denominator = self.value.denominator
        if denominator == 1:
            return str(self.value.numerator)
        rest, twos, fives = denominator, 0, 0
        while rest % 2 == 0:
            rest //= 2
            twos += 1
        while rest % 5 == 0:
            rest //= 5
            fives += 1
        if rest != 1:
            return None
        # Construct the finite decimal with integer arithmetic. Decimal division would
        # silently round values longer than the ambient Decimal context (normally 28).
        scale = max(twos, fives)
        scaled = self.value.numerator * (2 ** (scale - twos)) * (5 ** (scale - fives))
        return _scaled_decimal(scaled, scale)

    def rounded(self, digits: int = DISPLAY_DIGITS) -> str:
        """A labelled approximation; callers must show it as approximate when `exact_decimal` is None."""
        return _scaled_decimal(round(self.value * 10**digits), digits)


def _check_size(x: Fraction) -> Fraction:
    if abs(x.numerator).bit_length() + x.denominator.bit_length() > MAX_BITS:
        raise ExactError("too_large")
    return x


def _grouped(text: str, separator: str) -> str:
    fields = text.split(separator)
    if len(fields) == 1:
        if not text.isdecimal():
            raise ExactError("bad_number")
    else:
        first, *inner, last = fields
        western = 1 <= len(first) <= THOUSANDS_GROUP and all(len(group) == THOUSANDS_GROUP for group in inner)
        indian = 1 <= len(first) <= INDIAN_INNER_GROUP and bool(inner) and all(len(group) == INDIAN_INNER_GROUP for group in inner)
        if len(last) != THOUSANDS_GROUP or not (western or indian) or not all(group.isdecimal() for group in fields):
            raise ExactError("bad_number")
    return "".join(fields)


def _with_both_separators(sign: str, unsigned: str) -> Fraction:
    """A number with both a comma and a dot: the one written last is the decimal mark, the other groups thousands."""
    decimal = "," if unsigned.rfind(",") > unsigned.rfind(".") else "."
    if unsigned.count(decimal) != 1:
        raise ExactError("bad_number")
    whole, fraction = unsigned.split(decimal)
    if not fraction.isdecimal():
        raise ExactError("bad_number")
    return _check_size(Fraction(f"{sign}{_grouped(whole, '.' if decimal == ',' else ',')}.{fraction}"))


def _with_one_separator(sign: str, unsigned: str, separator: str) -> Fraction:
    """A number with one comma or one dot: a decimal mark unless the shape only fits a thousands group."""
    whole, fraction = unsigned.split(separator)
    ambiguous = bool(whole and whole.isdecimal() and int(whole) and len(whole) <= THOUSANDS_GROUP and len(fraction) == THOUSANDS_GROUP)
    if not fraction.isdecimal() or (whole and not whole.isdecimal()) or ambiguous:
        raise ExactError("bad_number")
    return _check_size(Fraction(f"{sign}{whole or '0'}.{fraction}"))


def _number(text: str) -> Fraction:
    # Unlike lenient imported-statement parsing, here every character is part of the number.
    text = text.strip()
    if not text or len(text) > MAX_EXPR or not re.fullmatch(r"[+-]?[\d.,]+", text):
        raise ExactError("bad_number")
    sign, unsigned = (text[0], text[1:]) if text[0] in "-+" else ("", text)
    comma, dot = unsigned.count(","), unsigned.count(".")
    if comma and dot:
        return _with_both_separators(sign, unsigned)
    separator = "," if comma else "."
    if comma + dot > 1:
        return _check_size(Fraction(sign + _grouped(unsigned, separator)))
    if comma + dot == 1:
        return _with_one_separator(sign, unsigned, separator)
    if not unsigned.isdecimal():
        raise ExactError("bad_number")
    return _check_size(Fraction(sign + unsigned))


class _Parser:
    def __init__(self, text: str) -> None:
        if not isinstance(text, str) or len(text) > MAX_EXPR or not text.strip():
            raise ExactError("bad_expression")
        self.tokens: list[str] = []
        pos = 0
        while pos < len(text):
            m = _TOKEN.match(text, pos)
            if m is None:
                if text[pos:].strip():
                    raise ExactError("bad_expression")
                break
            self.tokens.append(m.group(1) or m.group(2))
            pos = m.end()
        self.i = 0

    def peek(self) -> str | None:
        """Return the next token without consuming it, or None at the end."""
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self) -> str:
        """Consume and return the next token."""
        taken = self.tokens[self.i]
        self.i += 1
        return taken

    def parse(self) -> Fraction:
        """Parse the whole expression and return its value, rejecting trailing tokens."""
        value = self.sum()
        if self.peek() is not None:
            raise ExactError("bad_expression")
        return value

    def sum(self) -> Fraction:
        """Parse a sum or difference of products."""
        value = self.product()
        while self.peek() in ("+", "-"):
            op = self.take()
            right = self.product()
            value = _check_size(value + right if op == "+" else value - right)
        return value

    def product(self) -> Fraction:
        """Parse a product or quotient of unary terms."""
        value = self.unary()
        while self.peek() in ("*", "/"):
            op = self.take()
            right = self.unary()
            if op == "/":
                if right == 0:
                    raise ExactError("division_by_zero")
                value = _check_size(value / right)
            else:
                value = _check_size(value * right)
        return value

    def unary(self) -> Fraction:
        """Parse a unary plus or minus applied to a power."""
        if self.peek() in ("-", "+"):
            sign = self.take()
            inner = self.unary()
            return -inner if sign == "-" else inner
        return self.power()

    def power(self) -> Fraction:
        """Parse a power, right-associated, with an exponent that must be a whole number."""
        base = self.atom()
        if self.peek() in ("**", "^"):
            self.take()
            exponent = self.unary()
            if exponent.denominator != 1 or abs(exponent) > MAX_EXPONENT:
                raise ExactError("bad_exponent")
            if base == 0 and exponent < 0:
                raise ExactError("division_by_zero")
            if (abs(base.numerator).bit_length() + base.denominator.bit_length()) * abs(int(exponent)) > MAX_BITS * 2:
                raise ExactError("too_large")  # refused before the power is computed
            return _check_size(base ** int(exponent))
        return base

    def atom(self) -> Fraction:
        """Parse an atom: a number, a parenthesised expression or a function call."""
        head = self.peek()
        if head is None:
            raise ExactError("bad_expression")
        if head == "(":
            self.take()
            value = self.sum()
            if self.peek() != ")":
                raise ExactError("bad_expression")
            self.take()
            return value
        if head[0].isdigit() or head[0] in ".,":
            return _number(self.take())
        raise ExactError("bad_expression")


def calculate(expression: str) -> Number:
    """Evaluate +, -, *, /, ** (or ^) and parentheses exactly. Amounts may be written `1,250.50` or `1.250,50`; an ambiguous one (`1,250`) is refused."""
    return Number(_Parser(expression).parse())


# -- units: exact ratios to a base unit per dimension --------------------------------------------------------------------------------------------------------
_F = Fraction
UNITS: dict[str, tuple[str, Fraction]] = {
    "mm": ("length", _F(1, 1000)), "cm": ("length", _F(1, 100)), "m": ("length", _F(1)), "km": ("length", _F(1000)),
    "in": ("length", _F(254, 10000)), "ft": ("length", _F(3048, 10000)), "yd": ("length", _F(9144, 10000)), "mi": ("length", _F(1609344, 1000)),
    "mg": ("mass", _F(1, 1000000)), "g": ("mass", _F(1, 1000)), "kg": ("mass", _F(1)), "oz": ("mass", _F(28349523125, 1000000000000)), "lb": ("mass", _F(45359237, 100000000)),
    "ml": ("volume", _F(1, 1000)), "l": ("volume", _F(1)), "gal_us": ("volume", _F(3785411784, 1000000000)),
    "s": ("time", _F(1)), "min": ("time", _F(60)), "h": ("time", _F(3600)), "d": ("time", _F(86400)), "week": ("time", _F(604800)),
    "gal_imp": ("volume", _F(454609, 100000)),
    "m2": ("area", _F(1)), "cm2": ("area", _F(1, 10000)), "km2": ("area", _F(1000000)), "ha": ("area", _F(10000)),
    "ft2": ("area", _F(9290304, 100000000)), "acre": ("area", _F(40468564224, 10000000)),
    "j": ("energy", _F(1)), "kj": ("energy", _F(1000)), "wh": ("energy", _F(3600)), "kwh": ("energy", _F(3600000)),
    "mps": ("speed", _F(1)), "kph": ("speed", _F(5, 18)), "mph": ("speed", _F(1397, 3125)), "knot": ("speed", _F(463, 900)),
}  # fmt: skip
_KELVIN_TRANSFORMS = {
    "k": (_F(1), _F(0)),
    "c": (_F(1), _F(27315, 100)),
    "f": (_F(5, 9), _F(27315, 100) - 32 * _F(5, 9)),
}


def conversion_formula(source: str, target: str) -> tuple[Fraction, Fraction]:
    """Return the multiplier and offset that convert one unit to another."""
    if source in _KELVIN_TRANSFORMS and target in _KELVIN_TRANSFORMS:
        a, b = _KELVIN_TRANSFORMS[source]
        c, d = _KELVIN_TRANSFORMS[target]
        return a / c, (b - d) / c
    if source not in UNITS or target not in UNITS:
        raise ExactError("unknown_unit")
    (dim_a, ratio_a), (dim_b, ratio_b) = UNITS[source], UNITS[target]
    if dim_a != dim_b:
        raise ExactError("incompatible_units")
    return ratio_a / ratio_b, _F(0)


def convert(value: str, source: str, target: str) -> Number:
    """Convert an exact value from one unit to another and return it as an exact number."""
    amount = _number(str(value))
    multiplier, offset = conversion_formula(source, target)
    return Number(_check_size(amount * multiplier + offset))


# -- dates ------------------------------------------------------------------------------------------------------------------------------------------------------
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


def parse_date(text: str) -> date:
    """Parse an ISO date text into a date, raising an error when it is not valid."""
    if not isinstance(text, str) or not _ISO.match(text):
        raise ExactError("bad_date")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ExactError("bad_date") from None


def days_between(start: str, end: str) -> int:
    """Whole days from `start` to `end` (negative when `end` is earlier)."""
    return (parse_date(end) - parse_date(start)).days


def add_days(start: str, days: int) -> str:
    """Add a number of days to an ISO date and return the new date text."""
    if isinstance(days, bool) or not isinstance(days, int):
        raise ExactError("bad_number")
    try:
        return (parse_date(start) + timedelta(days=days)).isoformat()
    except OverflowError:
        raise ExactError("bad_date") from None


def add_months(start: str, months: int) -> tuple[str, bool]:
    """(date, clamped): January 31 plus one month is the last day of February and `clamped` is True, so the caller can say so."""
    if isinstance(months, bool) or not isinstance(months, int):
        raise ExactError("bad_number")
    d = parse_date(start)
    index = d.year * MONTHS + (d.month - 1) + months
    year, month = divmod(index, MONTHS)
    month += 1
    if not 1 <= year <= 9999:  # noqa: PLR2004
        raise ExactError("bad_date")
    last = monthrange(year, month)[1]
    return date(year, month, min(d.day, last)).isoformat(), d.day > last


def weekday(text: str) -> str:
    """Return the English weekday name of an ISO date."""
    return ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[parse_date(text).weekday()]


_INSTANT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))\Z")
_CANONICAL_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")
_CURRENCY_CODE = re.compile(r"[A-Z]{3}\Z")
_MICROSECOND = _F(1, 1_000_000)
_SECONDS_PER_DAY = 86_400


def _instant(value: str) -> datetime:
    if not _INSTANT.fullmatch(value) or value.endswith("-00:00"):
        raise ExactError("bad_instant")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ExactError("bad_instant") from None


def elapsed_seconds(start: str, end: str) -> Number:
    """One exact instant difference, never a duration guessed from a clock face or computed using floating-point total_seconds."""
    diff = _instant(end) - _instant(start)
    return Number(_F(diff.days * _SECONDS_PER_DAY + diff.seconds) + diff.microseconds * _MICROSECOND)


def _decimal(value: str) -> Fraction:
    # Amount and rate boxes use wire-style decimals, not an ambiguous separator or an unverified quote.
    if len(value) > MAX_EXPR or not _CANONICAL_DECIMAL.fullmatch(value):
        raise ExactError("bad_number")
    return _check_size(_F(value))


def money_sum(code: str, first: str, second: str) -> Number:
    """Add two money amounts in one currency exactly and return the sum."""
    if not _CURRENCY_CODE.fullmatch(code):
        raise ExactError("bad_currency")
    return Number(_check_size(_decimal(first) + _decimal(second)))


def apply_rate(amount: str, source: str, target: str, rate: str, dated: str) -> Number:
    """Apply a dated exchange rate to an amount and return the converted amount."""
    if source == target or not all(_CURRENCY_CODE.fullmatch(code) for code in (source, target)):
        raise ExactError("bad_currency")
    parse_date(dated)
    multiplier = _decimal(rate)
    if multiplier <= 0:
        raise ExactError("bad_rate")
    return Number(_check_size(_decimal(amount) * multiplier))


KINDS = ("arithmetic", "convert", "days_between", "add_days", "add_months", "weekday", "elapsed_seconds", "money_sum", "apply_rate")
_ARITY = {"arithmetic": 1, "convert": 3, "days_between": 2, "add_days": 2, "add_months": 2, "weekday": 1, "elapsed_seconds": 2, "money_sum": 3, "apply_rate": 5}
_RULE = {
    "arithmetic": "rational_expression",
    "convert": "exact_affine_units",
    "days_between": "gregorian_day_difference",
    "add_days": "gregorian_add_days",
    "add_months": "gregorian_clamp_month",
    "weekday": "gregorian_weekday",
    "elapsed_seconds": "offset_instant_seconds",
    "money_sum": "same_currency_decimals",
    "apply_rate": "owner_dated_rate",
}


def _whole(text: str) -> int:
    if not re.fullmatch(r"-?[0-9]{1,9}", text):
        raise ExactError("bad_number")
    return int(text)


def _numeric_result(number: Number) -> tuple[str, bool, str | None]:
    decimal = number.exact_decimal
    if decimal is not None:
        return decimal, True, None
    return f"{number.value.numerator}/{number.value.denominator}", False, number.rounded()


def _calculation_basis(kind: str, args: list[str]) -> dict[str, str]:
    basis = {"rule": _RULE[kind], "method": "exact_code_v1"}
    if kind == "convert":
        multiplier, addend = conversion_formula(args[1], args[2])
        basis.update(source_unit=args[1], target_unit=args[2], multiplier=str(multiplier), addend=str(addend))
    elif kind == "apply_rate":
        basis.update(source_currency=args[1], target_currency=args[2], multiplier=str(_decimal(args[3])), rate_date=args[4])
    elif kind == "money_sum":
        basis.update(target_currency=args[0])
    return basis


def compute(kind: str, args: list[str], *, explain: bool = False) -> dict[str, object]:
    """Typed computation and optional deterministic basis (legacy result shape otherwise)."""
    if kind not in _ARITY or len(args) != _ARITY[kind]:
        raise ExactError("bad_request")
    numeric: dict[str, Callable[..., Number]] = {
        "arithmetic": calculate,
        "convert": convert,
        "elapsed_seconds": elapsed_seconds,
        "money_sum": money_sum,
        "apply_rate": apply_rate,
    }
    exact, approximate, clamped = True, None, False
    if kind in numeric:
        value, exact, approximate = _numeric_result(numeric[kind](*args))
    elif kind == "days_between":
        value = str(days_between(args[0], args[1]))
    elif kind == "add_days":
        value = add_days(args[0], _whole(args[1]))
    elif kind == "add_months":
        value, clamped = add_months(args[0], _whole(args[1]))
    else:
        value = weekday(args[0])
    result: dict[str, object] = {"kind": kind, "value": value, "exact": exact, "approximate": approximate, "clamped": clamped}
    if explain or kind in ("elapsed_seconds", "money_sum", "apply_rate"):
        result["basis"] = _calculation_basis(kind, args)
    return result
