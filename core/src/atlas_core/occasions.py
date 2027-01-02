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
    """A remembered occasion for a person: the memory it came from, the person and the kind of occasion."""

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


TOPIC_PARTS = 5  # occasion|person|kind|date|every


def _held_reason(item: dict[str, Any]) -> str:
    """Why an occasion-shaped record is held back: its text was edited away from its date, or its topic is not a valid occasion."""
    parts = (item.get("topic") or "").split("|")
    well_formed = len(parts) == TOPIC_PARTS and _NAME.fullmatch(parts[1] or "") is not None and _KIND.fullmatch(parts[2] or "") is not None
    return "edited" if well_formed and item.get("category") == "commitment" else "malformed"


def _rows(items: list[dict[str, Any]], today: date, within_days: int | None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The open commitments in one snapshot of the records, plus the held records (id and reason). `within_days` None keeps every
    open commitment however far off. Pure: no second read."""
    out, held = [], []
    for item in items:
        found = _occasion(item)
        if found is None:
            if (item.get("topic") or "").startswith(OCCASION + "|"):
                held.append(
                    {"memory_id": item["memory_id"], "reason": _held_reason(item), "version": item["version"]}
                )  # UC-024: the repair form needs the version it read
            continue
        due = found.next_on(today)
        left = (due - today).days
        if within_days is None or left <= within_days:
            out.append(
                {
                    "memory_id": found.memory_id,
                    "person": found.person,
                    "kind": found.kind,
                    "due_on": due.isoformat(),
                    "days_left": left,
                    "overdue": left < 0,
                    "version": item["version"],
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
    """The owner's open commitments for `today` (civil date, owner timezone), every one however far off (UC-024: a commitment outside the
    default 30-day window must still be inspectable and reschedulable), and the held occasion records for review with their id and reason.
    One read of the store: the rows and the held list come from the same snapshot, so an edit between reads cannot split them."""
    rows, held = _rows(_snapshot(memory), today, None)
    return {"today": today.isoformat(), "commitments": rows, "held": held, "needs_review": len(held)}


def _held_occasion(memory: MemoryPort, memory_id: str) -> dict[str, Any]:
    item = memory.get(memory_id)
    if _occasion(item) is not None or (item.get("topic") or "").split("|", 1)[0] != OCCASION:
        raise CoreError("not_found")  # not a held occasion record (it is open, or not an occasion at all)
    return item


def repair_held(memory: MemoryPort, memory_id: str, expected_version: int, person: str, kind: str, on: date, *, yearly: bool = True) -> dict[str, Any]:
    """UC-024: repair a held occasion record in place instead of only removing it. The owner supplies the person, kind and date; they are
    checked by the same name and kind rules as a new date, and the record is replaced in one atomic store operation (the same as a
    reschedule), refused as a conflict when the held record changed since the owner read it (`expected_version`). Only held occasion
    records qualify; anything else is not_found."""
    _held_occasion(memory, memory_id)
    if not isinstance(on, date):
        raise CoreError("invalid_request")
    who, what = _person(person), _kind(kind)
    every = "yearly" if yearly else "once"
    text = _canonical(who, what, on.isoformat(), every)
    return memory.replace_commitment(memory_id, text, _topic(OCCASION, who, what, on.isoformat(), every), "commitment", expected_version)


def erases_on_done(memory: MemoryPort, memory_id: str) -> bool:
    """True when closing this occasion removes its memory (a one-off). Raises not_found for an unknown id."""
    found = _occasion(memory.get(memory_id))
    if found is None:
        raise CoreError("not_found")
    return not found.yearly


def erases_on_discard(memory: MemoryPort, memory_id: str) -> bool:
    """Discarding a held record always removes it, so this only checks that it is a held occasion record (not_found otherwise)."""
    _held_occasion(memory, memory_id)
    return True


def discard_held(memory: MemoryPort, memory_id: str) -> dict[str, Any]:
    """PRD-4-09: discarding a held record erases memory, which is category 3 (memory.erase). This function never erases: the API holds
    the request for the memory.erase approval and the approved retry removes the record there. Refused here without that approval."""
    _held_occasion(memory, memory_id)
    raise CoreError("conflict")  # erasure needs the memory.erase approval; see api._occasion_erasure


def preferences(memory: MemoryPort, person: str) -> list[str]:
    """Return the stored preference texts recorded for a person."""
    who = _person(person)
    return [
        item["text"]
        for item in memory.search(_topic(PREFERENCE, who), category="preference")["items"]
        if item.get("topic") == _topic(PREFERENCE, who) and item.get("provenance", {}).get("kind") in OWNER_KINDS
    ]


def prepare_message(drafts: DraftStore, commitment: dict[str, Any], to: list[str], subject: str, body: str) -> dict[str, Any]:
    """Keep a message for one tracked commitment as a draft only. It is never sent from here; the reply says so.
    The commitment id is kept inside the sealed draft, so the owner can see which commitment each draft belongs to."""
    message = {**check_message(to, subject, body), "for": commitment["memory_id"]}
    draft_id = "occasion-" + secrets.token_hex(8)
    drafts.save(draft_id, message)
    return {"draft_id": draft_id, "for": commitment["memory_id"], "sent": False, "status": "draft"}


DRAFT_ID = re.compile(r"occasion-[a-f0-9]{16}")


def draft_list(drafts: DraftStore, active: set[str] | None = None) -> list[dict[str, Any]]:
    """The owner's occasion drafts, for review: subject, recipients, linked commitment and status. The body is not in the list;
    the owner opens one draft to read it (draft_open). Nothing is sent. `link` is "current" when the linked commitment is still
    active, "archived" when it was replaced or closed (the draft then needs the owner to relink it). A draft that cannot be opened is skipped."""
    out = []
    for draft_id in drafts.ids():
        if not DRAFT_ID.fullmatch(draft_id):
            continue
        message = drafts.load(draft_id)
        if message is None or "for" not in message:
            continue
        link = "current" if active is None or message["for"] in active else "archived"
        out.append(
            {"draft_id": draft_id, "for": message["for"], "to": message["to"], "subject": message["subject"], "link": link, "status": "draft", "sent": False}
        )
    return out


def open_ids(memory: MemoryPort, today: date) -> set[str]:
    """Every open commitment's memory id, however far off (one snapshot). Used to tell whether a draft's link is still current."""
    rows, _held = _rows(_snapshot(memory), today, 36500)
    return {row["memory_id"] for row in rows}


def relink_drafts(drafts: DraftStore, old_id: str, new_id: str) -> int:
    """After a reschedule, every draft linked to the replaced commitment is linked to its replacement. Returns how many were relinked."""
    moved = 0
    for draft_id in drafts.ids():
        if not DRAFT_ID.fullmatch(draft_id):
            continue
        message = drafts.load(draft_id)
        if message is not None and message.get("for") == old_id:
            drafts.save(draft_id, {**message, "for": new_id})
            moved += 1
    return moved


def draft_edit(drafts: DraftStore, draft_id: str, to: list[str], subject: str, body: str) -> dict[str, Any]:
    """The owner edits one draft (recipients, subject, body). It stays linked to the same commitment, is kept sealed, and is not sent."""
    if not DRAFT_ID.fullmatch(draft_id):
        raise CoreError("invalid_request")
    message = drafts.load(draft_id)
    if message is None or "for" not in message:
        raise CoreError("not_found")
    edited = {**check_message(to, subject, body), "for": message["for"]}
    drafts.save(draft_id, edited)
    return {
        "draft_id": draft_id,
        "for": edited["for"],
        "to": edited["to"],
        "subject": edited["subject"],
        "body": edited["body"],
        "status": "draft",
        "sent": False,
    }


def preference_list(memory: MemoryPort) -> list[dict[str, Any]]:
    """The owner's recorded preferences, one per record, with the memory id so the owner can see and refer to each one."""
    out = []
    for item in memory.search("", category="preference", limit=None)["items"]:
        topic = item.get("topic") or ""
        if not topic.startswith(PREFERENCE + "|") or item.get("provenance", {}).get("kind") not in OWNER_KINDS:
            continue
        out.append({"memory_id": item["memory_id"], "person": topic.split("|", 1)[1], "text": item["text"]})
    return out


def draft_open(drafts: DraftStore, draft_id: str) -> dict[str, Any]:
    """The owner opens one draft and reads its body. Nothing is sent."""
    if not DRAFT_ID.fullmatch(draft_id):
        raise CoreError("invalid_request")
    message = drafts.load(draft_id)
    if message is None or "for" not in message:
        raise CoreError("not_found")
    return {
        "draft_id": draft_id,
        "for": message["for"],
        "to": message["to"],
        "subject": message["subject"],
        "body": message["body"],
        "status": "draft",
        "sent": False,
    }


def discard_draft(drafts: DraftStore, draft_id: str) -> dict[str, Any]:
    """The owner throws a draft away. Nothing was sent, so nothing is recalled."""
    if not DRAFT_ID.fullmatch(draft_id):
        raise CoreError("invalid_request")
    return {"draft_id": draft_id, "discarded": bool(drafts.delete(draft_id))}


def reschedule(memory: MemoryPort, memory_id: str, on: date, expected_version: int) -> dict[str, Any]:
    """Move an open occasion to a new date in one atomic store operation: the new record is written and the old one removed, or neither.
    A crash between the two steps leaves exactly one active commitment (see MemoryStore.replace_commitment)."""
    found = find(memory, memory_id)
    if found is None:
        raise CoreError("not_found")
    every = "yearly" if found.yearly else "once"
    text = _canonical(found.person, found.kind, on.isoformat(), every)
    return memory.replace_commitment(memory_id, text, _topic(OCCASION, found.person, found.kind, on.isoformat(), every), "commitment", expected_version)


def mark_done(memory: MemoryPort, memory_id: str) -> dict[str, Any]:
    """The owner closes a one-off commitment; it leaves the open list. A yearly date is kept and simply comes round again.
    PRD-4-09: closing a one-off erases its memory (category 3), so it is refused here; the API holds it for the memory.erase approval."""
    found = _occasion(memory.get(memory_id))
    if found is None:
        raise CoreError("not_found")
    if found.yearly:
        return {"memory_id": memory_id, "closed": False, "reason": "yearly"}
    raise CoreError("conflict")  # erasure needs the memory.erase approval; see api._occasion_erasure


__all__ = [
    "Occasion",
    "commitments",
    "discard_held",
    "draft_open",
    "erases_on_discard",
    "erases_on_done",
    "listing",
    "mark_done",
    "preferences",
    "prepare_message",
    "remember_date",
    "remember_preference",
    "repair_held",
]
