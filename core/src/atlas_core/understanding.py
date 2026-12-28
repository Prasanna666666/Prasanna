"""What one new mail or document means to the owner, worked out by the local model and checked by code.

The model reads one item at a time, in its own context, and says what kind of item it is, what it is about, and what is asked by when. The item is
untrusted data: whatever it says, the reply can only become one of the fixed kinds, a short line, a day and an amount. A day, an amount or any
number in the line that is not in the item itself is dropped. The result is a note for finding and ordering things, never evidence for an answer."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

ACTIONS = ("bill", "appointment_travel", "delivery", "reply_owed", "deadline")  # kinds that ask something of the owner
KINDS = (*ACTIONS, "information")
MAX_ABOUT = 90
MAX_TEXT = 6_000  # characters of one item the model reads; what an item asks is near its start
AMOUNT = re.compile(r"(?<![\w.,])(\d{1,7}[.,]\d{2})(?![\d])")
_NUMBER = re.compile(r"\d+")
_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class Meaning:
    """What the model found in one item, after the checks. All empty: it was read and nothing usable came back."""

    kind: str = "information"
    about: str = ""
    due: str | None = None
    amount: str | None = None


def names_day(text: str, day: date) -> bool:
    """Whether the item itself names this day: as 2026-01-05, 05/01/2026, 5.1.26 and the like, or as "5 January" or "Jan 5th"."""
    d, m = f"0?{day.day}", f"0?{day.month}"
    year = f"(?:{day.year}|{day.year % 100:02d})"
    if re.search(rf"(?<!\d)(?:{day.isoformat()}|{d}[./-]{m}[./-]{year}|{m}/{d}/{year})(?!\d)", text):
        return True
    month = rf"(?:{day:%B}|{day:%b})\.?"
    number = rf"{d}(?:st|nd|rd|th)?"
    return re.search(rf"(?<!\d){number}(?:\s+of)?\s+{month}(?![a-z])|\b{month}\s+{number}(?!\d)", text, re.IGNORECASE) is not None


def _about(value: Any, text: str) -> str:
    line = " ".join(value.split()) if isinstance(value, str) else ""
    known = set(_NUMBER.findall(text))
    if not line or not line.isprintable() or "://" in line or any(number not in known for number in _NUMBER.findall(line)):
        return ""
    return line if len(line) <= MAX_ABOUT else line[: MAX_ABOUT - 1].rsplit(" ", 1)[0] + "…"


def _due(value: Any, text: str) -> str | None:
    try:
        day = date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return day.isoformat() if day is not None and names_day(text, day) else None


def checked(reply: str, text: str) -> Meaning:
    """The model's reply as a Meaning, keeping only what the item itself supports. An unusable reply is an empty Meaning."""
    found = _OBJECT.search(reply)
    try:
        said = json.loads(found.group(0)) if found else None
    except (ValueError, RecursionError):
        said = None
    if not isinstance(said, dict):
        return Meaning()
    kind = said.get("kind")
    amount = said.get("amount")
    return Meaning(
        kind if kind in KINDS else "information",
        _about(said.get("about"), text),
        _due(said.get("due"), text),
        amount if isinstance(amount, str) and amount in AMOUNT.findall(text) else None,
    )
