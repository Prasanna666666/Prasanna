"""Which photo-derived documents are worth the model's time.

Local document files are always judged. Text extracted from photographs is judged when it contains a monetary amount and a term declared by an app (`apps.json`); unrelated photographs are not sent to the model.
"""

from __future__ import annotations

import os
import re

from . import apps

MIN_TEXT = 40  # an attachment with no readable text (an empty scan, a banner) has nothing to say
ATTACHMENT_KINDS = frozenset({"pdf", "image", "sheet", "doc", "csv"})
AMOUNT = re.compile(r"(?:€|\$|£|₹|\b(?:eur|usd|gbp|inr|rs\.?)\s?)\s?\d[\d.,]*\d|\b\d{1,3}(?:[.,]\d{3})*[.,]\d{2}\b", re.IGNORECASE)


def worth_reading(name: str, kind: str, text: str) -> bool:
    """Is text extracted from a photograph worth asking the model about?"""
    if os.environ.get("ATLAS_PICTURE_GATE", "on").lower() == "off":
        return len(text.strip()) >= MIN_TEXT
    if kind in ATTACHMENT_KINDS:  # local PDFs, scans, sheets and Word files are worth reading when they have text
        return len(text.strip()) >= MIN_TEXT
    if kind not in {"picture", "email"}:
        return len(text.strip()) >= MIN_TEXT
    if not AMOUNT.search(text):
        return False
    wanted = apps.terms()
    return any(word in wanted for word in re.findall(r"[^\W\d_]+", text.lower()))
