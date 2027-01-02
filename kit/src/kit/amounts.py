"""Amounts exactly as printed in a document."""

from __future__ import annotations

import re

CURRENCY = re.compile(r"[€$£₹]|\b(?:eur|usd|inr|gbp|rs)\b\.?", re.IGNORECASE)


def money_from_printed(text: str) -> int | None:
    """An amount exactly as printed in a document ('3.500,00', '1,234.56', '€ 61', '-3,50', '(12,00)'): the notation is read from the figure itself.

    A printed minus sign (leading, trailing, or accounting brackets) keeps the sign: a negative figure is returned negative."""
    printed = CURRENCY.sub("", str(text)).strip()
    negative = printed.startswith(("-", "−", "(")) or printed.endswith((")", "-", "−"))
    s = re.sub(r"\s", "", printed).strip("()+-−")
    if not re.fullmatch(r"\d[\d.,]*", s):
        return None
    m = re.search(r"[.,](\d{1,2})$", s)
    whole, frac = (s[: m.start()], m.group(1)) if m else (s, "0")
    whole = re.sub(r"[.,]", "", whole)
    if not whole.isdigit():
        return None
    value = int(whole) * 100 + int(frac.ljust(2, "0"))
    return -value if negative else value
