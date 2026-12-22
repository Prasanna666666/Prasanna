"""UC-024: family and social commitments. Owner-approved dates and preferences are remembered, a message for an occasion is prepared as a draft, and
each occasion is tracked as an open commitment until the owner marks it done. Nothing here sends anything: a prepared message is only an encrypted
draft in the DraftStore, and sending stays behind the owner's separate, approved send.

* **Owner-approved only.** A date or a preference is stored as the owner's own statement (no source), so nothing read from mail or a document can
  plant one.
* **Exact dates by code.** The next date of a yearly occasion, the days left and whether it is overdue are computed here, never by a model. A
  29 February occasion falls on 28 February in a year without one.
* **Bounded.** Names, kinds and messages are length-checked; a malformed value is refused, never repaired.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date
from typing import Any

from .errors import CoreError
from .mail_compose import DraftStore, check_message
from .memory import OWNER_KINDS, MemoryPort

OCCASION = "occasion"
PREFERENCE = "person"
_NAME = re.compile(r"[^\W\d_][\w .'-]{0,59}\Z")
_KIND = re.compile(r"[a-z][a-z_]{1,23}\Z")
MAX_LOOKAHEAD_DAYS = 366


@dataclass(frozen=True)
class Occasion:
    memory_id: str
    person: str
    kind: str
    first: date
    yearly: bool

    def next_on(self, today: date) -> date:
        """The date this occasion is next due on or after `today` (a one-off keeps its own date, even when past). No yearly occurrence falls before the approved first date."""
        if not self.yearly:
            return self.first
        if today < self.first:
            return self.first
        for year in (today.year, today.year + 1):
            due = _on_year(self.first, year)
            if due >= today and due >= self.first:
                return due
        raise AssertionError("unreachable")  # pragma: no cover - next year is always >= today


def _on_year(first: date, year: int) -> date:
    try:
        return first.replace(year=year)
    except ValueError:  # 29 February in a year without one
        return date(year, 2, 28)


def _person(name: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name.strip()):
        raise CoreError("invalid_request")
    return name.strip()


def _kind(kind: str) -> str:
    if not isinstance(kind, str) or not _KIND.fullmatch(kind):
        raise CoreError("invalid_request")
    return kind


def _topic(*parts: str) -> str:
    return "|".join(parts)


def _canonical(who: str, what: str, iso: str, every: str) -> str:
    """The one text an occasion record carries; a record whose text no longer matches its topic is not read as a date."""
    return f"{what.replace('_', ' ').capitalize()} of {who}: {iso} ({every})"


def remember_date(memory: MemoryPort, person: str, kind: str, on: date, *, yearly: bool = True) -> dict[str, Any]:
    """Store one owner-approved date (a birthday, an anniversary, a promised visit) as an open commitment."""
    who, what = _person(person), _kind(kind)
    if not isinstance(on, date):
        raise CoreError("invalid_request")
    every = "yearly" if yearly else "once"
    text = _canonical(who, what, on.isoformat(), every)
    return memory.remember(text, topic=_topic(OCCASION, who, what, on.isoformat(), every), category="commitment")


def remember_preference(memory: MemoryPort, person: str, preference: str) -> dict[str, Any]:
    """Store one owner-stated preference about a person (for example how they like to be contacted)."""
    who = _person(person)
    return memory.remember(preference, topic=_topic(PREFERENCE, who), category="preference")


def _occasion(item: dict[str, Any]) -> Occasion | None:
    parts = (item.get("topic") or "").split("|")
    if len(parts) != 5 or parts[0] != OCCASION or parts[4] not in {"yearly", "once"}:  # noqa: PLR2004 - the fixed topic layout
        return None
    if item.get("category") != "commitment" or item.get("provenance", {}).get("kind") not in OWNER_KINDS:
        return None  # an occasion is an owner-approved commitment; the same topic under another category or source is not one
    if not isinstance(parts[1], str) or not _NAME.fullmatch(parts[1]) or not _KIND.fullmatch(parts[2]):
        return None  # a saved topic that the dedicated name and kind rules would refuse is not listed
    try:
        first = date.fromisoformat(parts[3])
    except ValueError:
        return None
    if item.get("text") != _canonical(parts[1], parts[2], first.isoformat(), parts[4]):
        return None  # the text was changed after it was stored: it is not read as the approved date
    return Occasion(item["memory_id"], parts[1], parts[2], first, parts[4] == "yearly")


def _rows(items: list[dict[str, Any]], today: date, within_days: int) -> tuple[list[dict[str, Any]], int]:
    """The open commitments in one snapshot of the records, plus how many occasion records were held back. Pure: no second read."""
    out, held = [], 0
    for item in items:
        found = _occasion(item)
        if found is None:
            if (item.get("topic") or "").startswith(OCCASION + "|"):
                held += 1
            continue
        due = found.next_on(today)
        left = (due - today).days
        if left <= within_days:
            out.append(
                {
                    "memory_id": found.memory_id,
                    "person": found.person,
                    "kind": found.kind,
                    "due_on": due.isoformat(),
                    "days_left": left,
                    "overdue": left < 0,
                }
            )
    return sorted(out, key=lambda c: (c["days_left"], c["person"], c["kind"])), held


def _snapshot(memory: MemoryPort) -> list[dict[str, Any]]:
    return memory.search("", category="commitment", limit=None)["items"]  # every owner commitment, not the listing cap


def commitments(memory: MemoryPort, today: date, *, within_days: int = 30) -> list[dict[str, Any]]:
    """Open commitments due within `within_days` (and every overdue one-off), soonest first, with the exact days left."""
    if not 0 <= within_days <= MAX_LOOKAHEAD_DAYS:
        raise CoreError("invalid_request")
    return _rows(_snapshot(memory), today, within_days)[0]


def find(memory: MemoryPort, memory_id: str) -> Occasion | None:
    """The open occasion with this id, or None (an unknown, edited or malformed record is not a commitment to draft for)."""
    try:
        item = memory.get(memory_id)
    except CoreError:
        return None
    return _occasion(item)


def listing(memory: MemoryPort, today: date) -> dict[str, Any]:
    """The owner's open commitments for `today` (civil date, owner timezone) and how many occasion records are held back for review.
    One read of the store: the rows and the held count come from the same snapshot, so an edit between reads cannot split them."""
    rows, held = _rows(_snapshot(memory), today, 30)
    return {"today": today.isoformat(), "commitments": rows, "needs_review": held}


def preferences(memory: MemoryPort, person: str) -> list[str]:
    who = _person(person)
    return [
        item["text"]
        for item in memory.search(_topic(PREFERENCE, who), category="preference")["items"]
        if item.get("topic") == _topic(PREFERENCE, who) and item.get("provenance", {}).get("kind") in OWNER_KINDS
    ]


def prepare_message(drafts: DraftStore, commitment: dict[str, Any], to: list[str], subject: str, body: str) -> dict[str, Any]:
    """Keep a message for one tracked commitment as a draft only. It is never sent from here; the reply says so."""
    message = check_message(to, subject, body)
    draft_id = "occasion-" + secrets.token_hex(8)
    drafts.save(draft_id, message)
    return {"draft_id": draft_id, "for": commitment["memory_id"], "sent": False, "status": "draft"}


def mark_done(memory: MemoryPort, memory_id: str) -> dict[str, Any]:
    """The owner closes a one-off commitment; it leaves the open list. A yearly date is kept and simply comes round again."""
    item = memory.get(memory_id)
    found = _occasion(item)
    if found is None:
        raise CoreError("not_found")
    if found.yearly:
        return {"memory_id": memory_id, "closed": False, "reason": "yearly"}
    memory.delete([memory_id], "owner_request")
    return {"memory_id": memory_id, "closed": True}


__all__ = ["Occasion", "commitments", "listing", "mark_done", "preferences", "prepare_message", "remember_date", "remember_preference"]
