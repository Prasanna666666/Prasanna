"""Money as whole minor units (cents), converted without binary floating point.

`round(float(x) * 100)` loses a cent on amounts such as 1.005 (the float is 1.00499999...). Every amount a person or a model
gives is read as the decimal it was written as, and rounded once, half away from zero, to the minor unit."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

MINOR_DIGITS = 2  # how many decimals the stored minor unit holds (cents)
THOUSAND_DIGITS = 3  # digits after a thousands separator


def as_decimal(value: object) -> Decimal:
    """The decimal a number or text was written as. Booleans, empty text, NaN and infinity are not amounts."""
    if isinstance(value, bool) or value is None:
        raise ValueError("not an amount")
    try:
        found = Decimal(str(value).strip()) if isinstance(value, (str, int, float, Decimal)) else None
    except InvalidOperation as e:
        raise ValueError("not an amount") from e
    if found is None or not found.is_finite():
        raise ValueError("not an amount")
    return found


def currency_decimals(code: str) -> int:
    """How many decimals the currency has (two unless `currencies.json` says otherwise)."""
    try:
        table = json.loads(Path(__file__).with_name("currencies.json").read_text())["decimals"]
    except (OSError, ValueError, KeyError):
        return MINOR_DIGITS
    found = table.get(str(code or "").strip().upper())
    return found if isinstance(found, int) and not isinstance(found, bool) else MINOR_DIGITS


def check_fits(value: object, currency: str) -> None:
    """Atlas keeps hundredths. A currency with more decimals (KWD has three) cannot be kept exactly: an amount that really uses the extra decimal is refused instead of being rounded."""
    if value is None or currency_decimals(currency) <= MINOR_DIGITS:
        return
    exact = as_decimal(value) * (Decimal(10) ** MINOR_DIGITS)
    if exact != exact.to_integral_value():
        raise ValueError(
            f"{str(currency).upper()} has {currency_decimals(currency)} decimals but amounts are kept in hundredths, so {value} cannot be kept exactly"
        )
