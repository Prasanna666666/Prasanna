"""The ledger's facts as entries: facts about the same thing are one entry naming every source; payments mark bills paid; code adds the sums.

Linking is deterministic and conservative. Two facts are one thing only when they carry the same reference number, or (from different items) the
same party, amount and day, and nothing else they state disagrees. A fact that could belong to two different things stays on its own, and the model
is never asked. A bill is paid only when exactly one payment in the Finance records fits it and that payment fits no other bill. Sums are kept per
currency and never added across currencies."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from .ledger import Row
from .rules import load_rules
from .understanding import ACTIONS

OWED = ("bill", "deadline", "reply_owed")  # past their day they are overdue; an appointment or a delivery is only past
MIN_REFERENCE = 5
PAID_BEFORE, PAID_AFTER, PAID_WITHOUT_DAY = 20, 40, 60  # days around a bill's day in which a payment can be its payment
NAMES = {
    "bill": ("bill", "bills"),
    "appointment_travel": ("appointment or trip", "appointments and trips"),
    "delivery": ("delivery", "deliveries"),
    "reply_owed": ("reply owed", "replies owed"),
    "deadline": ("deadline", "deadlines"),
    "information": ("note", "notes"),
    "moment": ("moment", "moments"),
}
_WORD = re.compile(r"\w{3,}")


@dataclass(frozen=True)
class Payment:
    """One expense from the Finance records."""

    day: str
    amount: Decimal
    currency: str
    merchant: str
    note: str = ""


@dataclass(frozen=True)
class Entry:
    """One thing, with every item that states it."""

    kind: str
    about: str
    due: str | None
    amount: Decimal | None
    currency: str | None
    party: str
    reference: str
    rows: tuple[Row, ...]
    paid_on: str | None = None
    maybe_same: bool = False  # another entry may state the same thing; it could not be told, so both stand

    def status(self, today: date) -> str:
        """paid, overdue, past, upcoming or undated."""
        if self.paid_on is not None:
            return "paid"
        if self.due is None:
            return "undated"
        if date.fromisoformat(self.due) >= today:
            return "upcoming"
        return "overdue" if self.kind in OWED else "past"


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.casefold()))


def _same_party(first: str, second: str) -> bool:
    a, b = _words(first), _words(second)
    return bool(a and b) and (a <= b or b <= a)


def _reference(value: str) -> str:
    cleaned = re.sub(r"[\W_]", "", value).casefold()
    return cleaned if len(cleaned) >= MIN_REFERENCE else ""


def _agree(a: Row, b: Row) -> bool:
    """Nothing one states is denied by the other."""
    kinds = {a.kind, b.kind} - {"information"}
    if len(kinds) > 1 and kinds != {"bill", "deadline"}:
        return False
    if a.amount and b.amount and (Decimal(a.amount) != Decimal(b.amount) or (a.currency and b.currency and a.currency != b.currency)):
        return False
    if a.due and b.due and a.due != b.due:
        return False
    return not (a.party and b.party and not _same_party(a.party, b.party))


def _same(a: Row, b: Row) -> bool:
    if _reference(a.reference) and _reference(a.reference) == _reference(b.reference):
        return True
    if a.source_id == b.source_id or (_reference(a.reference) and _reference(b.reference)):
        return False
    return bool(a.amount and b.amount and a.due and b.due and _same_party(a.party, b.party))


def _groups(rows: Sequence[Row]) -> list[list[Row]]:
    groups: list[list[Row]] = []
    for row in rows:
        fitting = [group for group in groups if all(_agree(row, other) for other in group) and any(_same(row, other) for other in group)]
        if len(fitting) == 1:
            fitting[0].append(row)
        else:  # none, or several that could not be told apart
            groups.append([row])
    return groups


def _entry(group: list[Row]) -> Entry:
    kinds = [row.kind for row in group if row.kind != "information"]
    kind = "bill" if "bill" in kinds else (kinds[0] if kinds else "information")
    lead = next((row for row in group if row.kind == kind), group[0])

    def first(name: str) -> str:
        return str(next((value for row in [lead, *group] if (value := getattr(row, name))), ""))

    amount = first("amount")
    return Entry(
        kind, first("about"), first("due") or None, Decimal(amount) if amount else None, first("currency") or None, first("party"),
        first("reference"), tuple(group),
    )  # fmt: skip


def _twins(entries: list[Entry]) -> list[Entry]:
    """Mark unpaid entries that state the same sum for the same party and could be one thing."""
    seen: dict[tuple[str, Decimal, str | None], list[int]] = {}
    for at, entry in enumerate(entries):
        if entry.amount is not None and entry.party:
            seen.setdefault((entry.kind, entry.amount, entry.currency), []).append(at)
    marked = set()
    for places in seen.values():
        for at in places:
            for other in places:
                a, b = entries[at], entries[other]
                differ = _reference(a.reference) and _reference(b.reference) and _reference(a.reference) != _reference(b.reference)
                if at < other and not differ and _same_party(a.party, b.party) and (a.due == b.due or not a.due or not b.due):
                    marked |= {at, other}
    return [replace(entry, maybe_same=True) if at in marked else entry for at, entry in enumerate(entries)]


def _fits(entry: Entry, payment: Payment) -> bool:
    if entry.amount is None or payment.amount != abs(entry.amount) or payment.currency != entry.currency:
        return False
    named = _reference(entry.reference)
    if not (_same_party(entry.party, payment.merchant) or (named and named in _reference(f"{payment.merchant} {payment.note}"))):
        return False
    paid = date.fromisoformat(payment.day)
    if entry.due:
        due = date.fromisoformat(entry.due)
        return due - timedelta(days=PAID_BEFORE) <= paid <= due + timedelta(days=PAID_AFTER)
    made = [date.fromisoformat(row.dated[:10]) for row in entry.rows if row.dated]
    return bool(made) and min(made) <= paid <= min(made) + timedelta(days=PAID_WITHOUT_DAY)


def _paid(entries: list[Entry], payments: Sequence[Payment]) -> list[Entry]:
    fits = {at: [p for p, payment in enumerate(payments) if _fits(entry, payment)] for at, entry in enumerate(entries) if entry.kind == "bill"}
    claims: dict[int, int] = {}
    for places in fits.values():
        for place in places:
            claims[place] = claims.get(place, 0) + 1
    return [
        replace(entry, paid_on=payments[fits[at][0]].day) if len(fits.get(at, ())) == 1 and claims[fits[at][0]] == 1 else entry
        for at, entry in enumerate(entries)
    ]


def link(rows: Sequence[Row], payments: Sequence[Payment] = ()) -> list[Entry]:
    """The entries of these facts, the nearest day first and the undated last."""
    entries = _paid(_twins([_entry(group) for group in _groups(rows)]), payments)
    return sorted(entries, key=lambda e: (e.due is None, e.due or "", e.kind, e.party, e.about))


def select(
    entries: Sequence[Entry], kinds: Collection[str] = (), *, due_from: str | None = None, due_to: str | None = None, unpaid: bool = False
) -> list[Entry]:
    """The entries of these kinds (all that ask something, when none is named) in this range of days."""
    wanted = set(kinds) or set(ACTIONS)
    return [
        entry
        for entry in entries
        if entry.kind in wanted
        and not (unpaid and entry.paid_on)
        and (due_from is None or (entry.due is not None and entry.due >= due_from))
        and (due_to is None or (entry.due is not None and entry.due <= due_to))
    ]


def matching(entries: Sequence[Entry], query: str) -> list[Entry]:
    """The entries that share words with these search words, the best first."""
    words = _words(query)
    scored = [(len(words & _words(" ".join((e.about, e.party, e.reference, *(r.title for r in e.rows))))), at, e) for at, e in enumerate(entries)]
    return [entry for score, _, entry in sorted(scored, key=lambda s: (-s[0], s[1])) if score]


def totals(entries: Sequence[Entry]) -> dict[str, Decimal]:
    """The unpaid sums per currency ("" where the items name none). Currencies are never added together."""
    out: dict[str, Decimal] = {}
    for entry in entries:
        if entry.amount is not None and entry.paid_on is None:
            out[entry.currency or ""] = out.get(entry.currency or "", Decimal(0)) + entry.amount
    return out


def money(amount: Decimal, currency: str | None) -> str:
    """The sum as it is shown."""
    return f"{currency} {amount:,.2f}" if currency else f"{amount:,.2f} (currency not stated)"


def total_text(entries: Sequence[Entry]) -> str:
    """Every currency's unpaid sum, side by side."""
    return "; ".join(money(amount, currency) for currency, amount in sorted(totals(entries).items()))


def _label(source_type: str) -> str:
    return str(load_rules().raw["source_types"].get(source_type, {}).get("label") or source_type)


def sources_text(entry: Entry) -> str:
    """Where the entry comes from, each item once."""
    seen = dict.fromkeys(f"{_label(row.source_type)}: {row.title}" for row in entry.rows)
    return "; ".join(seen)


def line(entry: Entry, today: date) -> str:
    """One entry in words."""
    name = entry.party or entry.about or NAMES[entry.kind][0]
    status = entry.status(today)
    parts = [name if not entry.about or entry.about == name else f"{name}, {entry.about}"]
    if entry.amount is not None:
        parts.append(money(entry.amount, entry.currency))
    if status == "paid":
        parts.append(f"paid on {entry.paid_on}")
    elif status == "overdue":
        parts.append(f"overdue since {entry.due}")
    elif entry.due:
        parts.append(f"{'due' if entry.kind in OWED else 'on'} {entry.due}")
    else:
        parts.append("no day stated")
    if entry.reference:
        parts.append(f"ref {entry.reference}")
    if entry.maybe_same:
        parts.append("may be the same as another one listed")
    return " · ".join(parts)


def read_line(coverage: Mapping[str, Mapping[str, int]]) -> str:
    """How far the reading has got, per source: "your documents: read 40 of 52 (10 waiting, 2 could not be read)"."""
    parts = []
    for source, counts in coverage.items():
        if not counts["total"]:
            continue
        rest = [
            f"{counts[name]} {words}"
            for name, words in (("waiting", "waiting"), ("unreadable", "could not be read"), ("skipped", "social mail not read"))
            if counts[name]
        ]
        parts.append(f"{_label(source)}: read {counts['read']} of {counts['total']}" + (f" ({', '.join(rest)})" if rest else ""))
    return "; ".join(parts)


def incomplete(coverage: Mapping[str, Mapping[str, int]]) -> bool:
    """Whether anything that should have been read has not been."""
    return any(counts["waiting"] or counts["unreadable"] for counts in coverage.values())


def answer_text(chosen: Sequence[Entry], kinds: Collection[str], today: date, coverage: Mapping[str, Mapping[str, int]]) -> str:
    """The whole list asked for, written by code from the ledger."""
    one, many = NAMES[next(iter(kinds))] if len(kinds) == 1 else ("thing to see to", "things to see to")
    if chosen:
        parts = [f"Here {'is' if len(chosen) == 1 else 'are'} the {len(chosen)} {one if len(chosen) == 1 else many} I found:"]
        parts += [f"- {line(entry, today)} (from {sources_text(entry)})" for entry in chosen]
        if total := total_text(chosen):
            parts.append(f"Still to pay in total: {total}.")
    else:
        parts = [f"I found no {many} for that."]
    if incomplete(coverage):
        parts.append(f"This may be incomplete, because not everything has been read yet. {read_line(coverage)}.")
    return "\n".join(parts)


def passages(chosen: Sequence[Entry]) -> list[dict[str, Any]]:
    """The exact words behind each entry, one passage per place, in the form every other passage takes."""
    out: dict[tuple[str, int, int], dict[str, object]] = {}
    for entry in chosen:
        for row in entry.rows:
            out.setdefault(
                (row.source_id, row.start, row.end),
                {
                    "evidence": {
                        "source_id": row.source_id,
                        "source_type": row.source_type,
                        "version_sha256": row.version_sha256,
                        "locator": {"kind": "span_only"},
                        "span": {"start": row.start, "end": row.end},
                    },
                    "text": row.quote,
                },
            )
    return list(out.values())
