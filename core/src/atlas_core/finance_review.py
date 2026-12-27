"""The Finance review workspace (UC-017, SCR-04): exceptions prepared by code, each with the records and document lines it rests on.

Atlas prepares; the owner decides. Look-alike records, unusual charges, statements that do not add up, past-due bills, and receipts, invoices and
contracts with no recorded payment are listed as exceptions. A receipt or invoice is matched by code only when exactly one recorded expense has its
payee, amount and currency on the same day and no other document of that kind claims it; a payment on another date is a candidate the owner
confirms or corrects. Nothing is merged, deleted, paid or traded, currencies are never added together, and a balance is only what a statement states.

A document's figures are read from labelled lines only. A missing, repeated or ambiguous figure is reported as unread, never guessed.
Every decision is bound to a digest of exactly what was shown, so a decision about something that has since changed is refused.
"""

from __future__ import annotations

import hashlib
import json
import re
from calendar import monthrange
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from typing import Any

from .errors import CoreError
from .finance_calc import (
    CalcError,
    StatementCheck,
    Tx,
    all_transactions,
    matching_bills,
    possible_duplicates,
    previous_month,
    recorded_money,
    statement_checks,
    total,
    transactions,
    unusual,
)
from .official_letter import read_letter
from .records import Record
from .recordstore import FinanceChange, StoredRecords, StoreError

PAPER_WORDS = ("receipt", "kassabon", "bon", "invoice", "factuur", "contract", "agreement", "overeenkomst")
MAX_PAPERS = 200  # documents read for one view; more than that is said, never hidden
MAX_ITEMS, MAX_ROWS, MAX_LISTED, MAX_CANDIDATES, MAX_UNREAD = 60, 25, 100, 8, 20
MAX_SCANNED = 20_000  # characters of one document
HEADING_LINES = 5  # a document says what it is in its first lines; a passing mention later does not make it a receipt
MATCH_DAYS, NEAR_DAYS = 60, 3
LABEL = 120
MAX_MONTHS = 120

_KINDS = (
    ("contract", re.compile(r"\b(?:contract|agreement|overeenkomst)\b", re.I)),
    ("invoice", re.compile(r"\b(?:invoice|factuur)\b", re.I)),
    ("receipt", re.compile(r"\b(?:receipt|kassabon|bon)\b", re.I)),
)
_LABELLED = re.compile(r"^[ \t]*([^:\r\n]{1,40}?)[ \t]*:[ \t]*(\S[^\r\n]*?)[ \t]*$", re.M)
_PAYEE = frozenset({"from", "payee", "merchant", "store", "supplier", "provider", "van", "winkel", "leverancier"})
_AMOUNT = {
    "receipt": frozenset({"total", "total paid", "amount paid", "paid", "amount", "totaal", "totaal betaald", "betaald", "bedrag"}),
    "invoice": frozenset({"amount due", "total due", "te betalen", "totaal te betalen"}),
    "contract": frozenset({"monthly amount", "monthly fee", "monthly payment", "monthly price", "maandbedrag", "bedrag per maand"}),
}
_DATE = {
    "receipt": frozenset({"date", "paid on", "date paid", "purchase date", "datum", "betaald op"}),
    "invoice": frozenset({"due date", "payment due", "due", "vervaldatum", "uiterste betaaldatum"}),
    "contract": frozenset({"start date", "starts on", "start", "begindatum", "ingangsdatum"}),
}
_ENDS = frozenset({"end date", "ends on", "einddatum"})
_INVOICE_PAID = frozenset({"paid on", "date paid", "betaald op"})  # an invoice's own payment date; its due date is never one
_DATE_KIND = {"receipt": "payment_date", "invoice": "due_date", "contract": "start_date"}
ORIGINAL_LINE_LIMIT = 4096
QUOTE = 200  # characters of one document line shown; a longer line is cut and said to be cut
_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}  # "$" is several currencies, so it is not read as one
_NUMBER = r"[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{2}|[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]{2}|[0-9]{1,12}(?:[.,][0-9]{2})?"
_MONEY = re.compile(rf"(?:([A-Z]{{3}}|[€£₹])[ \t]*({_NUMBER})|({_NUMBER})[ \t]*([A-Z]{{3}}|[€£₹]))")
_ENTERED, _BANK, _EARLIER = "manual-fin-", "bank-", "legacy-"


@dataclass(frozen=True)
class Paper:
    """What one owner document states, each figure with the line it was read from."""

    source_id: str
    version: str
    name: str
    kind: str  # receipt | invoice | contract
    payee: str  # empty when the document does not label one: then nothing is matched by code
    amount: Decimal
    currency: str
    day: str  # the date the document states for its kind: a receipt's date, an invoice's due date, a contract's start
    ends: str
    quotes: tuple[str, ...]  # the labelled lines, whitespace normalised and cut to QUOTE characters
    paid_on: str = ""  # the payment date: a receipt's date, or the one an invoice states; "" when none is stated
    lines: tuple[int, ...] = ()  # the 1-based line of each quote in the document
    truncated: bool = False  # a quote was cut to QUOTE characters


@dataclass(frozen=True)
class Papers:
    """The documents read for one view. `state` is off (no Documents permission: none was read), partial or ready."""

    state: str = "off"
    found: tuple[Paper, ...] = ()
    unread: tuple[tuple[str, str], ...] = ()  # (kind, file name) of documents that say they are one but do not state it clearly
    checked: int = 0


def _clean(text: str, limit: int = LABEL) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]


def _payee_key(text: str) -> str:
    return " ".join(text.casefold().split())


def _money(text: str) -> tuple[Decimal, str] | None:
    found = _MONEY.fullmatch(text.strip())
    if found is None:
        return None
    unit, number = found.group(1) or found.group(4), found.group(2) or found.group(3)
    if number[-3:-2] == ",":  # 1.234,50 and 34,50: a decimal comma
        number = number.replace(".", "").replace(",", ".")
    try:
        amount = recorded_money(number.replace(",", ""))
    except CalcError:
        return None
    return (amount, _SYMBOLS.get(unit, unit)) if amount > 0 else None


def _day(text: str) -> str | None:
    """The one date a value states. A date that can be read two ways (05/06/2026) is not a date here."""
    dates = read_letter(text).dates
    return str(dates[0]["date"]) if len(dates) == 1 and not dates[0]["ambiguous"] else None


def paper_kind(text: str) -> str | None:
    """Return the kind of paper a document text appears to be, or None when it is not recognised."""
    heading = " ".join([line for line in text[:MAX_SCANNED].splitlines() if line.strip()][:HEADING_LINES])
    return next((kind for kind, words in _KINDS if words.search(heading)), None)


def _labelled_lines(text: str) -> list[tuple[str, str, str, int]]:
    """Every labelled line in the scanned part of a document: (label, value, whole matched line, line number)."""
    return [(m.group(1).strip().casefold(), m.group(2), m.group(0), text.count("\n", 0, m.start()) + 1) for m in _LABELLED.finditer(text[:MAX_SCANNED])]


def _with_label(lines: list[tuple[str, str, str, int]], labels: frozenset[str]) -> list[tuple[str, str, str, int]]:
    """The labelled lines whose label is one of these."""
    return [line for line in lines if line[0] in labels]


def _paper_fields(kind: str, lines: list[tuple[str, str, str, int]]) -> tuple[list, list, list, list, list] | None:
    """The labelled lines for each field of this kind of paper, or None when an amount or date is missing or stated twice, or a field repeats."""
    payees, amounts, dates, ends = (_with_label(lines, labels) for labels in (_PAYEE, _AMOUNT[kind], _DATE[kind], _ENDS))
    paid = _with_label(lines, _INVOICE_PAID) if kind == "invoice" else []
    if len(amounts) != 1 or len(dates) != 1 or len(payees) > 1 or len(ends) > 1 or len(paid) > 1:
        return None
    return payees, amounts, dates, ends, paid


def _paper_figures(kind: str, amounts: list, dates: list, ends: list, paid: list) -> tuple[tuple[Decimal, str], str, str, str] | None:
    """(money, date, last date, paid date) read from the fields, or None when a figure is invalid or the dates are out of order."""
    money, day = _money(amounts[0][1]), _day(dates[0][1])
    last = _day(ends[0][1]) if kind == "contract" and ends else ""
    paid_on = (_day(paid[0][1]) if paid else (day if kind == "receipt" else "")) or ""
    if money is None or day is None or last is None or (last and last < day) or (paid and not paid_on):
        return None
    return money, day, last, paid_on


def read_paper(source_id: str, version: str, name: str, text: str) -> Paper | None:
    """The one payment a document states, or None when its amount or date is missing, stated twice or ambiguous. An invoice's date is its due
    date; it is a payment date only when the invoice states a payment date of its own."""
    kind = paper_kind(text)
    if kind is None:
        return None
    fields = _paper_fields(kind, _labelled_lines(text))
    if fields is None:
        return None
    payees, amounts, dates, ends, paid = fields
    figures = _paper_figures(kind, amounts, dates, ends, paid)
    if figures is None:
        return None
    money, day, last, paid_on = figures
    used = [*payees, *amounts, *dates, *(ends if last else []), *paid]
    excerpts = [_clean(line[2], QUOTE + 1) for line in used]
    payee = _clean(payees[0][1]) if payees else ""
    return Paper(
        source_id,
        version,
        _clean(name) or "Checked scan",
        kind,
        payee,
        money[0],
        money[1],
        day,
        last,
        tuple(e[:QUOTE] for e in excerpts),
        paid_on=paid_on,
        lines=tuple(line[3] for line in used),
        truncated=any(len(e) > QUOTE for e in excerpts),
    )


def original_lines(paper: Paper, text: str, relative_path: str) -> dict[str, Any]:
    """The labelled spans the matching code used, now copied without whitespace normalisation.

    The caller has already checked the indexed version against its original bytes and permission.
    Text is extracted/owner-reviewed text, not an assertion about PDF layout or the file encoding.
    """
    lines = text.split("\n")
    if any(not 1 <= number <= len(lines) for number in paper.lines):
        raise CoreError("conflict")
    return {
        "source_id": paper.source_id,
        "version": paper.version,
        "path": relative_path,
        "lines": [
            {"number": number, "text": lines[number - 1][:ORIGINAL_LINE_LIMIT], "truncated": len(lines[number - 1]) > ORIGINAL_LINE_LIMIT}
            for number in paper.lines
        ],
    }


def read_papers(sources: Iterable[tuple[str, str, str, str]], complete: bool) -> Papers:
    """`sources` is (source id, text version, file name, text). An identical copy of a document counts once."""
    found: list[Paper] = []
    unread: list[tuple[str, str]] = []
    seen: set[str] = set()
    checked = 0
    for source_id, version, name, text in sorted(sources):
        checked += 1
        kind = paper_kind(text)
        if kind is None or version in seen:
            continue
        seen.add(version)
        paper = read_paper(source_id, version, name, text)
        if paper is None:
            unread.append((kind, _clean(name) or "Checked scan"))
        else:
            found.append(paper)
    return Papers("ready" if complete else "partial", tuple(found), tuple(unread), checked)


# ---- exceptions -------------------------------------------------------------------------------------------------------------------------------


@dataclass
class Item:
    """One exception or settled match. `view` is what the owner sees; `refs` are the records a decision acts on; `evidence` is what it is bound to."""

    view: dict[str, Any]
    span: tuple[str, str]
    open: bool
    refs: dict[str, str] = field(default_factory=dict)
    evidence: str = ""


Notes = Mapping[str, tuple[str, str | None, str, int]]  # item id -> (decision, record id, evidence digest, revision)


@dataclass(frozen=True)
class Ledger:
    """One consistent read of the Finance store: its records, the bill links and the owner's review decisions."""

    records: list[Record]
    bills: Mapping[str, tuple[str | None, int]]
    notes: Notes


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def _item_id(kind: str, *parts: str) -> str:
    return f"{kind}-{_digest(list(parts))[:32]}"


def _source(record_id: str) -> str:
    return next(
        (name for prefix, name in ((_ENTERED, "entered"), (_BANK, "bank_statement"), (_EARLIER, "earlier_app")) if record_id.startswith(prefix)), "record"
    )


def _row(tx: Tx) -> dict[str, Any]:
    return {
        "record_id": tx.record_id,
        "date": tx.day,
        "amount": str(recorded_money(tx.amount)),
        "currency": tx.currency,
        "kind": tx.kind,
        "payee": _clean(tx.merchant),
        "category": _clean(tx.category),
        "source": _source(tx.record_id),
    }


def _stamp(tx: Tx) -> list[str]:
    return [tx.record_id, tx.day, str(tx.amount), tx.currency, tx.kind, tx.merchant]


def _view(kind: str, identity: str, state: str, reason: str, when: str, amount: Decimal, currency: str, **more: Any) -> dict[str, Any]:
    return {
        "id": identity,
        "kind": kind,
        "state": state,
        "reason": reason,
        "date": when,
        "amount": str(recorded_money(amount)),
        "currency": currency,
        "records": [],
        "actions": [],
        **more,
    }


def _duplicate_items(every: list[Tx], notes: Notes) -> list[Item]:
    known = {t.record_id: t for t in every}
    out = []
    for group in possible_duplicates(every):
        members = [known[i] for i in group]
        identity, first = _item_id("duplicate", *group), members[0]
        kept = notes.get(identity, ("",))[0] == "settled"
        view = _view(
            "duplicate",
            identity,
            "settled" if kept else "open",
            "kept_separate" if kept else "looks_repeated",
            first.day,
            first.amount,
            first.currency,
            payee=_clean(first.merchant),
            records=[_row(t) for t in members[:MAX_ROWS]],
            actions=["reopen"] if kept else ["repeat", "settle"],
        )
        out.append(Item(view, (first.day, first.day), not kept))
    for t in every:
        if t.duplicate_of:
            view = _view(
                "duplicate",
                _item_id("duplicate", "confirmed", t.record_id),
                "confirmed",
                "repeat_confirmed",
                t.day,
                t.amount,
                t.currency,
                payee=_clean(t.merchant),
                records=[_row(t), _row(known[t.duplicate_of])],
                actions=["reopen"],
            )
            out.append(Item(view, (t.day, t.day), False, {"repeat": t.record_id}))
    return out


def _unusual_items(txs: list[Tx], notes: Notes) -> list[Item]:
    known = {t.record_id: t for t in txs}
    out = []
    for u in unusual(txs):
        t = known[u.record_id]
        identity, evidence = _item_id("unusual", u.record_id), _digest(_stamp(t))
        note = notes.get(identity, ("", None, "", 0))
        kept = note[0] == "settled" and note[2] == evidence
        view = _view(
            "unusual",
            identity,
            "settled" if kept else "open",
            "expected" if kept else "larger_than_usual",
            u.day,
            u.amount,
            u.currency,
            payee=_clean(t.merchant),
            records=[_row(t)],
            typical=format(u.typical, "f"),
            actions=["reopen"] if kept else ["settle"],
        )
        out.append(Item(view, (u.day, u.day), not kept, evidence=evidence))
    return out


def _statement_items(checks: list[StatementCheck], txs: list[Tx]) -> list[Item]:
    """A statement whose recorded entries do not add up to its stated closing balance. It settles only when the records do."""
    known = {t.record_id: t for t in txs}
    out = []
    for check in checks:
        if check.matched or _unverified(check):
            continue
        rows = [known[i] for i in check.transaction_ids if i in known]
        view = _view(
            "statement",
            _item_id("statement", check.statement_id or "", check.start, check.end, check.currency),
            "open",
            "statement_difference",
            check.end,
            check.closing,
            check.currency,
            records=[_row(t) for t in rows[:MAX_ROWS]],
            more_records=max(0, len(check.transaction_ids) - min(len(rows), MAX_ROWS)),
            difference=str(check.difference),
            expected=str(check.computed_closing),
            period_start=check.start,
        )
        out.append(Item(view, (check.start, check.end), True))
    return out


def _unverified(check: StatementCheck) -> bool:
    """An archived statement whose own rows cannot be proved: its stated balance stands, but nothing is reconciled to it."""
    return (check.statement_id or "").startswith(_EARLIER) and not check.archive_membership_verified


def _bill_status(paid: bool, dropped: bool, saved: Any, candidate: Any, match: Any) -> tuple[str, str, list[str]]:
    """The state, reason and owner actions of one bill, decided in this order: confirmed, settled, needs review, open."""
    if paid:
        return "confirmed", "confirmed_by_owner", ["reopen"]
    if dropped:
        return "settled", "no_payment_expected", ["reopen"]
    if saved is not None:
        return "needs_review", "evidence_changed", ["reopen", *(["link"] if candidate else [])]
    if candidate is not None:
        return "open", "one_possible_payment", ["link"]
    return "open", "several_possible_payments" if match else "no_payment_recorded", [] if match else ["settle"]


def _bill_items(ledger: Ledger, txs: list[Tx], today: str) -> list[Item]:
    known = {t.record_id: t for t in txs}
    out = []
    for record, match in matching_bills(ledger.records, txs):
        saved = ledger.bills.get(record.record_id, (None, 0))[0]
        candidate = match.get("matching_expense_id")
        paid = saved is not None and saved == candidate
        identity = _item_id("bill", record.record_id)
        evidence = _digest([record.date[:10], record.fields["amount"], record.fields["currency"], record.fields.get("merchant", record.title)])
        note = ledger.notes.get(identity, ("", None, "", 0))
        dropped = saved is None and candidate is None and note[0] == "settled" and note[2] == evidence  # a payment that turns up later asks again
        if not paid and saved is None and candidate is None and record.date[:10] > today:
            continue  # not due and nothing recorded: an upcoming bill, not an exception
        state, reason, actions = _bill_status(paid, dropped, saved, candidate, match)
        view = _view(
            "bill",
            identity,
            state,
            reason,
            record.date[:10],
            Decimal(record.fields["amount"]),
            record.fields["currency"],
            payee=_clean(record.fields.get("merchant", record.title)),
            actions=actions,
        )
        if paid and saved is not None:
            view["records"] = [_row(known[saved])]
        elif candidate is not None:
            view["candidates"] = [_candidate(known[candidate], Decimal(record.fields["amount"]), ["same_payee", "same_amount"])]
        out.append(Item(view, (record.date[:10], record.date[:10]), not (paid or dropped), {"plan": record.record_id}, evidence))
    return out


def _candidate(tx: Tx, stated: Decimal, why: list[str]) -> dict[str, Any]:
    return {**_row(tx), "why": why, "difference": str(recorded_money(tx.amount - stated))}


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _exact(paper: Paper, txs: Iterable[Tx]) -> list[Tx]:
    key = _payee_key(paper.payee)
    if not key or not paper.paid_on:
        return []  # an invoice's due date is not a payment date: with no payment date stated, nothing is matched by code
    # Exact means the same day. A payment on another date is only a candidate, which the owner reviews.
    return [t for t in txs if t.amount == paper.amount and _payee_key(t.merchant) == key and _days(paper.paid_on, t.day) == 0]


def _candidates(paper: Paper, txs: Iterable[Tx]) -> list[dict[str, Any]]:
    """Recorded expenses that could be this payment, the strongest reasons first. A suggestion only: the owner chooses."""
    ranked = []
    for t in txs:
        gap = abs(_days(paper.paid_on or paper.day, t.day))  # measured from the payment date when one is stated, else from the due date
        monthly = paper.kind == "contract"
        within = _in_term(paper, t) if monthly else gap <= MATCH_DAYS
        why = []
        if within and paper.payee and _payee_key(t.merchant) == _payee_key(paper.payee):
            why.append("same_payee")
        if within and t.amount == paper.amount:
            why.append("same_amount")
        if gap <= NEAR_DAYS and not monthly and paper.paid_on:
            why.append("near_date")
        if why:
            ranked.append(
                (-(4 * ("same_amount" in why) + 3 * ("same_payee" in why) + ("near_date" in why)), gap, t.record_id, _candidate(t, paper.amount, why))
            )
    return [row for *_, row in sorted(ranked, key=lambda r: r[:3])[:MAX_CANDIDATES]]


def _paper_view(paper: Paper, state: str, reason: str) -> dict[str, Any]:
    return _view(
        paper.kind,
        _item_id("paper", paper.source_id),
        state,
        reason,
        paper.day,
        paper.amount,
        paper.currency,
        payee=paper.payee,
        document={
            "source_id": paper.source_id,
            "name": paper.name,
            "version": paper.version,
            "quotes": list(paper.quotes),
            "lines": list(paper.lines),
            "excerpt_normalized": True,  # the quotes are whitespace-normalised copies of the lines, not the file's bytes
            "excerpt_truncated": paper.truncated,
        },
        date_kind=_DATE_KIND[paper.kind],
        **({"ends": paper.ends} if paper.ends else {}),
        **({"paid_on": paper.paid_on} if paper.kind == "invoice" and paper.paid_on else {}),
    )


def _link_evidence(paper: Paper, tx: Tx) -> str:
    return _digest([paper.version, _stamp(tx)])


def _single_exact(mine: list[Paper], free: list[Tx], noted: dict[str, tuple[str, Any, str, int]]) -> dict[str, list[Tx]]:
    """The unclaimed payments that match each document exactly; a document the owner has decided on is offered none."""
    return {
        p.source_id: []
        if noted[p.source_id][0] == "linked" or (noted[p.source_id][0] in ("settled", "manual") and noted[p.source_id][2] == p.version)
        else _exact(p, [t for t in free if t.currency == p.currency])
        for p in mine
    }


def _single_state(p: Paper, decision: str, evidence: str, tx: Tx | None, found: list[Tx], wanted: Counter) -> tuple[str, str, list[Tx]]:
    """(state, reason, payments) for one receipt or invoice, from its saved decision and the payments that match it exactly."""
    if decision == "settled" and evidence == p.version:
        return "settled", "no_payment_expected", []
    if decision == "linked" and tx is not None and evidence == _link_evidence(p, tx):
        return "confirmed", "confirmed_by_owner", [tx]
    if decision in ("linked", "settled") or (decision == "manual" and evidence != p.version):
        return "needs_review", "evidence_changed", []
    if len(found) == 1 and wanted[found[0].record_id] == 1:
        return "matched", "matched_exactly", found
    if found:
        return "open", "several_possible_payments", []
    return "open", "no_payment_recorded", []


def _linked_papers(papers: list[Paper], expenses: list[Tx], noted: Mapping[str, tuple]) -> dict[str, Tx]:
    """The payment the owner linked to each paper, for papers whose link is still recorded and whose payment is still there."""
    known = {t.record_id: t for t in expenses}
    return {p.source_id: known[n[1]] for p in papers if (n := noted[p.source_id])[0] == "linked" and n[1] in known}


def _taken_by_exact(exact: Mapping[str, list[Tx]], noted: Mapping[str, tuple], wanted: Counter) -> set[str]:
    """The payments that one paper matches exactly and no other paper also matches, unless the owner decided that paper by hand."""
    return {
        found[0].record_id
        for source_id, found in exact.items()
        if noted[source_id][0] not in ("manual", "settled", "linked") and len(found) == 1 and wanted[found[0].record_id] == 1
    }


def _single_items(kind: str, papers: list[Paper], expenses: list[Tx], notes: Notes) -> list[Item]:
    """Receipts, or invoices. One recorded payment settles one document of each kind: a claimed payment is not offered again."""
    mine = [p for p in papers if p.kind == kind]
    noted = {p.source_id: notes.get(_item_id("paper", p.source_id), ("", None, "", 0)) for p in mine}
    linked = _linked_papers(mine, expenses, noted)
    claimed = {t.record_id for t in linked.values()}
    free = [t for t in expenses if t.record_id not in claimed]
    exact = _single_exact(mine, free, noted)
    wanted = Counter(t.record_id for found in exact.values() for t in found)
    taken = _taken_by_exact(exact, noted, wanted)
    out = []
    for p in mine:
        decision, _, evidence, _ = noted[p.source_id]
        state, reason, records = _single_state(p, decision, evidence, linked.get(p.source_id), exact[p.source_id], wanted)
        pool = [t for t in free if t.currency == p.currency and t.record_id not in taken]
        out.append(_paper_item(p, _paper_view(p, state, reason), records, _candidates(p, pool)))
    return out


def _paper_item(paper: Paper, view: dict[str, Any], records: list[Tx], candidates: list[dict[str, Any]]) -> Item:
    view["records"] = [_row(t) for t in records[:MAX_ROWS]]
    if len(records) > MAX_ROWS:
        view["more_records"] = len(records) - MAX_ROWS
    if records:
        view["difference"] = str(recorded_money(records[-1].amount - paper.amount))
    if candidates and view["state"] != "settled":
        view["candidates"] = candidates
    opened = view["state"] in ("open", "needs_review")
    link = ["link"] if view.get("candidates") else []
    view["actions"] = [*link, *(["settle"] if opened else ["reopen"])]
    return Item(view, (paper.day, paper.ends or "9999-12-31") if paper.kind == "contract" else (paper.day, paper.day), opened, evidence=paper.version)


def _months(first: str, last: str) -> list[str]:
    out: list[str] = []
    while first <= last and len(out) < 1200:  # noqa: PLR2004 - a hundred years: a bound, not a business rule
        out.append(last)
        last = previous_month(last)
    return out[::-1]


def _in_term(paper: Paper, tx: Tx) -> bool:
    return paper.day <= tx.day <= (paper.ends or tx.day)


def _expected_months(paper: Paper, covered: list[str], today: str) -> list[str]:
    """The finished months of the contract's term that the records in its currency reach."""
    if not covered:
        return []
    last = min(previous_month(today[:7]), max(covered), paper.ends[:7] or max(covered))
    return _months(max(paper.day[:7], min(covered)), last)


def _latest_per_payee(txs: Iterable[Tx]) -> list[Tx]:
    """One expense, the latest, for each payee and amount: enough to say which payment a monthly contract is."""
    latest = {(_payee_key(t.merchant), t.amount): t for t in sorted(txs, key=lambda t: (t.day, t.record_id))}
    return list(latest.values())


def _overlap_view(shared: list[Tx], contracts: list[Paper], mine: Mapping[str, list[Tx]]) -> dict[str, Any]:
    """The payments two or more contracts cover, each with every contract document that claims it. Empty when nothing overlaps."""
    if not shared:
        return {}
    rows = [
        {**_row(t), "claimed_by": [{"source_id": q.source_id, "name": q.name} for q in contracts if any(u.record_id == t.record_id for u in mine[q.source_id])]}
        for t in shared[:MAX_ROWS]
    ]
    return {"overlaps": rows}


def _contract_state(
    p: Paper, decision: str, evidence: str, ok: bool, paid: list[Tx], missing: list[str], shared: list[Tx]
) -> tuple[str, str, list[Tx], list[str], list[Tx]]:
    """The state and reason of one contract, with the paid, missing and shared lists that state leaves in place."""
    if decision == "settled" and evidence == p.version:
        return "settled", "no_payment_expected", [], [], []
    if (decision in ("settled", "linked") and not ok) or (decision == "manual" and evidence != p.version):
        return "needs_review", "evidence_changed", [], missing, shared
    if shared:
        return "open", "overlapping_contracts", paid, missing, shared
    if not paid:
        return "open", "no_payment_recorded", paid, missing, shared
    if missing:
        return "open", "months_missing", paid, missing, shared
    state, reason = ("confirmed", "confirmed_by_owner") if ok else ("matched", "matched_exactly")
    return state, reason, paid, missing, shared


def _contract_links(contracts: list[Paper], expenses: dict[str, Tx], notes: Notes) -> dict[str, tuple[str, str, Tx | None, bool]]:
    """Each contract's saved decision, the expense it is linked to, and whether that link still matches the contract's current terms."""
    links: dict[str, tuple[str, str, Tx | None, bool]] = {}  # source id -> (decision, evidence, linked expense, linked and still the same)
    for p in contracts:
        decision, chosen, evidence, _ = notes.get(_item_id("paper", p.source_id), ("", None, "", 0))
        tx = expenses.get(chosen or "") if decision == "linked" else None
        links[p.source_id] = (decision, evidence, tx, tx is not None and evidence == _link_evidence(p, tx))
    return links


def _contract_owners(contracts: list[Paper], links: dict[str, tuple[str, str, Tx | None, bool]]) -> dict[str, set[str]]:
    """Expense id -> the contracts the owner linked it to (only links that still match)."""
    owners: dict[str, set[str]] = {}
    for p in contracts:
        tx, ok = links[p.source_id][2], links[p.source_id][3]
        if tx is not None and ok:
            owners.setdefault(tx.record_id, set()).add(p.source_id)
    return owners


def _contract_claims(
    p: Paper,
    expenses: dict[str, Tx],
    links: dict[str, tuple[str, str, Tx | None, bool]],
    owners: dict[str, set[str]],
) -> list[Tx]:
    """The expenses this contract's terms cover, in date order. A current settled or manual review releases its payment from contention."""
    decision, evidence, tx, ok = links[p.source_id]
    payee = _payee_key(tx.merchant if tx is not None and ok else p.payee)
    amount = tx.amount if tx is not None and ok else p.amount
    if (decision in ("settled", "manual") and evidence == p.version) or not payee:
        return []  # only the CURRENT settled/manual review releases this payment; changed terms still contend
    found = (
        t
        for t in expenses.values()
        if t.currency == p.currency and t.amount == amount and _payee_key(t.merchant) == payee and _in_term(p, t)
        and p.source_id in owners.get(t.record_id, {p.source_id})
    )  # fmt: skip
    return sorted(found, key=lambda t: (t.day, t.record_id))


def _contract_item(
    p: Paper,
    contracts: list[Paper],
    expected: list[str],
    same: list[Tx],
    links: dict[str, tuple[str, str, Tx | None, bool]],
    mine: dict[str, list[Tx]],
    counted: Counter,
) -> Item:
    """The review item for one contract: its state, the months it is missing and the payments it is offered."""
    decision, evidence, _, ok = links[p.source_id]
    shared = [t for t in mine[p.source_id] if counted[t.record_id] > 1]
    paid = [t for t in mine[p.source_id] if counted[t.record_id] == 1]
    missing = [m for m in expected if m not in {t.month for t in paid}]
    state, reason, paid, missing, shared = _contract_state(p, decision, evidence, ok, paid, missing, shared)
    view = _paper_view(p, state, reason)
    if state != "settled":
        view |= {"missing_months": missing[-MAX_ROWS:], "more_missing_months": max(0, len(missing) - MAX_ROWS)}
    view |= _overlap_view(shared, contracts, mine)
    offered = _candidates(p, shared) if shared else _candidates(p, _latest_per_payee(same))  # an overlapping payment is offered to be linked
    item = _paper_item(p, view, paid, offered)
    if state == "open" and (paid or ok):
        view["actions"].append("reopen")  # a wrong match with missing months can also be taken back
    return item


def _contract_items(papers: list[Paper], txs: list[Tx], notes: Notes, today: str) -> list[Item]:
    """A contract's monthly amount against the months the records cover. A month the records do not reach is unknown, not missed. A payment that
    the terms of two contracts both cover is not counted for either: it is listed as overlapping until the owner links it to one of them."""
    expenses = {t.record_id: t for t in txs if t.kind == "expense"}
    contracts = [p for p in papers if p.kind == "contract"]
    links = _contract_links(contracts, expenses, notes)
    owners = _contract_owners(contracts, links)
    mine = {p.source_id: _contract_claims(p, expenses, links, owners) for p in contracts}
    counted = Counter(t.record_id for found in mine.values() for t in found)
    out = []
    for p in contracts:
        expected = _expected_months(p, [t.month for t in txs if t.currency == p.currency], today)
        same = [t for t in expenses.values() if t.currency == p.currency]
        out.append(_contract_item(p, contracts, expected, same, links, mine, counted))
    return out


def _items(ledger: Ledger, every: list[Tx], checks: list[StatementCheck], papers: Papers, today: str) -> list[Item]:
    txs = [t for t in every if not t.duplicate_of]
    expenses = [t for t in txs if t.kind == "expense"]
    found = [
        *_duplicate_items(every, ledger.notes),
        *_unusual_items(txs, ledger.notes),
        *_statement_items(checks, txs),
        *_bill_items(ledger, txs, today),
        *_single_items("invoice", list(papers.found), expenses, ledger.notes),
        *_single_items("receipt", list(papers.found), expenses, ledger.notes),
        *_contract_items(list(papers.found), txs, ledger.notes, today),
    ]
    return sorted(found, key=lambda item: (item.view["date"], item.view["id"]), reverse=True)


def _with_review(item: Item, grant: str, ledger: Ledger) -> dict[str, Any]:
    """The item with the digest its decision must repeat: the grant, exactly what is shown and the saved decision's revision."""
    note = ledger.notes.get(item.view["id"])
    bill = ledger.bills.get(item.refs.get("plan", ""))
    return {**item.view, "review": _digest([grant, item.view, item.evidence, None if note is None else note[3], bill])}


# ---- figures by date and currency ---------------------------------------------------------------------------------------------------------------


def _balance(checks: list[StatementCheck], currency: str, until: str) -> dict[str, Any]:
    """The latest stated closing balance in this currency, as of its own date. Without a statement the balance is unknown: it is never worked out."""
    stated = [c for c in checks if c.currency == currency and c.end <= until]
    if not stated:
        return {"state": "unknown"}
    latest = max(stated, key=lambda c: (c.end, c.start))
    if len([c for c in stated if c.end == latest.end]) > 1:
        return {"state": "several", "as_of": latest.end}  # more than one account: which balance is meant is the owner's to say
    return {
        "state": "stated",
        "amount": str(latest.closing),
        "as_of": latest.end,
        "checked": "not_checked" if _unverified(latest) else "adds_up" if latest.matched else "differs",
        **({"statement_id": latest.statement_id} if latest.statement_id is not None else {}),
    }


def _middle(values: list[tuple[Decimal, str]]) -> tuple[Decimal, str]:
    return sorted(values)[(len(values) - 1) // 2]


def _whole_month(month: str, first: str, until: str) -> bool:
    """Is every day of this month inside the owner's dates? Part of a month would read as a cheap month."""
    year, number = int(month[:4]), int(month[5:])
    return first <= f"{month}-01" and until >= f"{month}-{monthrange(year, number)[1]}"


def _baseline(txs: list[Tx], currency: str, balance: dict[str, Any], today: str, dates: tuple[str, str]) -> dict[str, Any]:
    """What a scenario starts from: the middle recorded month (a real month, never an average) and how far the other finished months are from it."""
    months = sorted({t.month for t in txs if t.month < today[:7] and _whole_month(t.month, *dates)})
    out: dict[str, Any] = {"currency": currency, "months": len(months)}
    if balance["state"] == "stated":
        out |= {"starting_balance": balance["amount"], "balance_as_of": balance["as_of"]}
    if not months:
        return out
    out["months_without_records"] = len(_months(months[0], months[-1])) - len(months)
    for name in ("income", "expense"):
        recorded = {t.month for t in txs if t.kind == name}
        kind_months = [m for m in months if m in recorded]  # a month with no record of this kind is unknown for it, never zero
        if not kind_months:
            continue  # no finished month has this kind: the baseline has no figure for it
        sums = [(total(t for t in txs if t.month == m and t.kind == name), m) for m in kind_months]
        middle, month = _middle(sums)
        out |= {name: str(middle), f"{name}_month": month}
        if len(kind_months) > 1:
            out[f"{name}_spread"] = str(recorded_money(max(max(sums)[0] - middle, middle - min(sums)[0])))
    return out


def scenario(asked: Mapping[str, Any], baseline: Mapping[str, Any]) -> dict[str, Any]:
    """The owner's assumptions carried forward month by month in exact decimals. The low and high cases use the owner's own ranges; without a range or a
    starting balance the answer says it is unknown. An amount cannot fall below zero in the low or high case."""
    with localcontext() as context:
        context.prec = 60
        given = {k: recorded_money(asked[k]) for k in ("income", "expense", "one_off", "income_range", "expense_range", "starting_balance") if k in asked}
        months, zero = int(asked["months"]), Decimal(0)
        once = given.get("one_off", zero)
        ranged = "income_range" in given and "expense_range" in given
        nets = {"expected": given["income"] - given["expense"]}
        if ranged:
            spread_in, spread_out = given["income_range"], given["expense_range"]
            nets["low"] = max(zero, given["income"] - spread_in) - (given["expense"] + spread_out)
            nets["high"] = given["income"] + spread_in - max(zero, given["expense"] - spread_out)
        start = given.get("starting_balance")
        cases = []
        for name in ("low", "expected", "high"):
            if name not in nets:
                continue
            net = nets[name]
            case = {"case": name, "net_per_month": str(recorded_money(net)), "change": str(recorded_money(net * months - once))}
            if start is not None:
                case["ending_balance"] = str(recorded_money(start + net * months - once))
                below = next((m for m in range(1, months + 1) if start + net * m - once < 0), None)
                if below is not None:
                    case["below_zero_in_month"] = str(below)
            cases.append(case)
        out: dict[str, Any] = {"currency": asked["currency"], "months": months, "cases": cases, "range": "given" if ranged else "not_given"}
        out["balance"] = "given" if start is not None else "unknown"
        if "income" in baseline and "expense" in baseline:
            recorded = (Decimal(baseline["income"]) - Decimal(baseline["expense"])) * months
            out |= {"recorded_change": str(recorded_money(recorded)), "difference": str(recorded_money(nets["expected"] * months - once - recorded))}
    return out


def _flow(txs: list[Tx], kind: str) -> str:
    """The total of one kind in this currency. With no record of that kind the total is unknown, not zero."""
    rows = [t for t in txs if t.kind == kind]
    return str(total(rows)) if rows else "unknown"


def _currency_view(txs: list[Tx], currency: str, checks: list[StatementCheck], until: str) -> dict[str, Any]:
    income, expense = _flow(txs, "income"), _flow(txs, "expense")
    return {
        "currency": currency,
        "count": len(txs),
        "income": income,
        "expense": expense,
        "net": "unknown" if "unknown" in (income, expense) else str(recorded_money(Decimal(income) - Decimal(expense))),
        "balance": _balance(checks, currency, until),
    }


def _currency_views(shown: list, named: list[str], only: str | None, checks: list, until: str, first: str, today: str) -> tuple[list, list]:
    """One view and one baseline for each named currency the owner asked for, in the order of `named`."""
    views, baselines = [], []
    for currency in [c for c in named if only in (None, c)]:
        mine = [t for t in shown if t.currency == currency]
        views.append(_currency_view(mine, currency, checks, until))
        baselines.append(_baseline(mine, currency, views[-1]["balance"], today, (first, until)))
    return views, baselines


def _scenario_for(plan: Mapping[str, Any] | None, baselines: list) -> Any:
    """The scenario result for the owner's plan, or None when no plan was asked for."""
    if plan is None:
        return None
    return scenario(plan, next((b for b in baselines if b["currency"] == plan["currency"]), {}))


def _papers_summary(papers: Papers) -> dict[str, Any]:
    """The Finance papers' state and the first unread names, as shown to the owner."""
    return {
        "state": papers.state,
        "checked": papers.checked,
        "read": len(papers.found),
        "unread": [{"kind": kind, "name": name} for kind, name in papers.unread[:MAX_UNREAD]],
        "unread_count": len(papers.unread),
    }


def _ready_workspace(  # noqa: PLR0913 - one argument per part of the ready payload
    asked: Mapping[str, Any],
    today: str,
    named: list[str],
    views: list,
    papers: Papers,
    opened: list,
    closed: list,
    items: list,
    records: list,
    baselines: list,
    planned: Any,
) -> dict[str, Any]:
    """The ready workspace payload from the computed parts."""
    return {
        "state": "ready",
        "today": today,
        **{name: asked[name] for name in ("from", "to", "currency") if name in asked},
        "known_currencies": named,
        "currencies": views,
        "exceptions": opened[:MAX_ITEMS],
        "exception_count": len(opened),
        "exceptions_everywhere": sum(1 for i in items if i.open),
        "settled": closed[:MAX_ITEMS],
        "settled_count": len(closed),
        "papers": _papers_summary(papers),
        "records": [_row(t) for t in records[:MAX_LISTED]],
        "record_count": len(records),
        "baselines": baselines,
        **({} if planned is None else {"scenario": planned}),
        "computed_by_code": True,
    }


def workspace(ledger: Ledger, papers: Papers, asked: Mapping[str, Any], grant: str, today: str) -> dict[str, Any]:
    """The whole view for the owner's dates and currency. Dates and currency choose what is shown; how something is judged always uses every record."""
    first, until, only = asked.get("from", "0001-01-01"), asked.get("to", "9999-12-31"), asked.get("currency")
    if first > until:
        raise CoreError("invalid_request")
    try:
        every = all_transactions(ledger.records)
        txs = transactions(ledger.records)
        checks = statement_checks(ledger.records, txs)
        items = _items(ledger, every, checks, papers, today)
        shown = [t for t in txs if first <= t.day <= until and only in (None, t.currency)]
        named = sorted({t.currency for t in txs} | {c.currency for c in checks} | {i.view["currency"] for i in items})
        views, baselines = _currency_views(shown, named, only, checks, until, first, today)
        planned = _scenario_for(asked.get("scenario"), baselines)
    except CalcError as error:
        return {"state": "failed", "code": error.code}  # e.g. a duplicate mark that no longer fits its original: no figure is shown
    chosen = [i for i in items if i.span[0] <= until and i.span[1] >= first and only in (None, i.view["currency"])]
    opened, closed = ([_with_review(i, grant, ledger) for i in chosen if i.open is state] for state in (True, False))
    records = sorted(shown, key=lambda t: (t.day, t.record_id), reverse=True)
    return _ready_workspace(asked, today, named, views, papers, opened, closed, items, records, baselines, planned)


# ---- decisions ----------------------------------------------------------------------------------------------------------------------------------


def _repeat_change(view: Mapping[str, Any], asked: Mapping[str, Any], chosen: Any) -> FinanceChange:
    """The duplicate mark for a `repeat` decision: the chosen record must be a different one shown in the same item."""
    members = {row["record_id"] for row in view["records"]}
    if chosen not in members or asked.get("original_id") not in members or chosen == asked["original_id"]:
        raise StoreError("conflict")
    return FinanceChange("duplicate", str(chosen), asked["original_id"])


def _link_change(item: Any, view: Mapping[str, Any], txs: list, papers: Papers, chosen: Any) -> FinanceChange:
    """The bill or note change for a `link` decision: the chosen record must be one of the item's candidates."""
    if chosen not in {row["record_id"] for row in view.get("candidates", [])}:
        raise StoreError("conflict")
    if "plan" in item.refs:
        return FinanceChange("bill", item.refs["plan"], chosen)
    paper = next(p for p in papers.found if _item_id("paper", p.source_id) == view["id"])
    return FinanceChange("note", view["id"], chosen, "linked", _link_evidence(paper, next(t for t in txs if t.record_id == chosen)))


def _taken_back_change(item: Any, view: Mapping[str, Any]) -> FinanceChange:
    """The change for the remaining decisions (taking a mark back): the same match is not made again by code."""
    if "repeat" in item.refs:
        return FinanceChange("duplicate", item.refs["repeat"], None)
    if "plan" in item.refs and view["state"] != "settled":
        return FinanceChange("bill", item.refs["plan"], None)
    # Taking back a match leaves the document for the owner to link: the same match is not made again by code.
    back = "manual" if "document" in view and view["state"] != "settled" else None
    return FinanceChange("note", view["id"], None, back, item.evidence)


def plan_change(ledger: Ledger, papers: Papers, asked: Mapping[str, Any], grant: str, today: str) -> FinanceChange:
    """The one store change an owner's decision makes, or `conflict` when what they saw is no longer what is there."""
    try:
        every = all_transactions(ledger.records)
        txs = transactions(ledger.records)
        items = _items(ledger, every, statement_checks(ledger.records, txs), papers, today)
    except CalcError:
        raise StoreError("conflict") from None
    item = next((i for i in items if i.view["id"] == asked["id"]), None)
    decision = asked["decision"]
    if item is None or decision not in item.view["actions"] or _with_review(item, grant, ledger)["review"] != asked["review"]:
        raise StoreError("conflict")
    view, chosen = item.view, asked.get("record_id")
    if decision == "repeat":
        return _repeat_change(view, asked, chosen)
    if decision == "link":
        return _link_change(item, view, txs, papers, chosen)
    if decision == "settle":
        return FinanceChange("note", view["id"], None, "settled", item.evidence)
    return _taken_back_change(item, view)


def review(source: StoredRecords, papers: Papers, asked: Mapping[str, Any], grant: str, today: date) -> dict[str, Any]:
    """Review the finance ledger against the papers and return the review result for the owner's question."""
    return workspace(Ledger(*source.finance_ledger()), papers, asked, grant, today.isoformat())


def decide(
    source: StoredRecords,
    papers: Papers,
    asked: Mapping[str, Any],
    grant: str,
    today: date,
    commit_if_permitted: Callable[[Callable[[], None]], bool],
) -> dict[str, str]:
    """One owner decision, saved in the encrypted Finance store. No record's amount changes and nothing is deleted, sent or paid."""
    try:
        source.change_finance_review(lambda *saved: plan_change(Ledger(*saved), papers, asked, grant, today.isoformat()), commit_if_permitted)
    except StoreError as error:
        raise CoreError(error.code if error.code == "source_denied" else "conflict") from None
    return {"id": asked["id"], "decision": asked["decision"]}


# SCR-05 (here because it reads labelled lines as the Finance papers do): the owner's own travel quotes and booking confirmations, read from labelled lines only. A missing, repeated or ambiguous figure is not guessed.
TRAVEL_PAPER_WORDS = ("quote", "quotation", "offer", "offerte", "booking", "reservation", "ticket", "boarding", "confirmation")
MAX_TRAVEL_PAPERS = 100
_BOOKING = re.compile(r"\b(?:booking confirmation|reservation|e-ticket|ticket|boarding pass)\b", re.I)
_QUOTE = re.compile(r"\b(?:quote|quotation|offer|offerte)\b", re.I)
_TRAVEL = re.compile(r"\b(?:travel|trip|flight|hotel|train|ferry|bus|rail|stay)\b", re.I)
_LABELS = {
    "provider": frozenset({"provider", "supplier", "airline", "hotel", "operator", "from"}),
    "total": frozenset({"total", "total price", "price", "total paid"}),
    "per_person": frozenset({"price per person", "fare per person"}),
    "reference": frozenset({"reference", "booking reference", "confirmation number"}),
    "free_until": frozenset({"free cancellation until"}),
    "refund_until": frozenset({"refund until", "refundable until"}),
    "fee": frozenset({"cancellation fee", "refund fee"}),
    "refundable": frozenset({"refundable", "refund terms"}),
}


def _travel_kind(text: str) -> str | None:
    """'booking' or 'quote' from the document's heading lines; None for any other document."""
    heading = " ".join([line for line in text[:MAX_SCANNED].splitlines() if line.strip()][:HEADING_LINES])
    if _BOOKING.search(heading):
        return "booking"
    if _QUOTE.search(heading) and _TRAVEL.search(heading):
        return "quote"
    return None


def _travel_labels(text: str) -> dict[str, list[tuple[str, int, str]]]:
    """Every labelled value in the scanned part, grouped by the fact it states."""
    found: dict[str, list[tuple[str, int, str]]] = {key: [] for key in _LABELS}
    for match in _LABELLED.finditer(text[:MAX_SCANNED]):
        label = match.group(1).strip().casefold()
        for key, names in _LABELS.items():
            if label in names:
                found[key].append((match.group(2), text.count("\n", 0, match.start()) + 1, match.group(0)))
    return found


def _travel_terms(found: dict[str, list[tuple[str, int, str]]]) -> tuple[dict[str, str], tuple[Decimal, str], Any, str] | None:
    """The one price and its terms (fee, refund date), or None when the price, fee, date or cancellation terms are not clear."""
    if not _single_price_found(found):
        return None
    one = {key: values[0][0] for key, values in found.items() if values}
    price = _money(one.get("total") or one["per_person"])
    fee = _money(one["fee"]) if "fee" in one else None
    until_text = one.get("free_until") or one.get("refund_until")
    until = _day(until_text) if until_text else None
    if _terms_unclear(one, price, fee, until_text, until):
        return None
    return one, price, fee, until


def _single_price_found(found: dict[str, list[tuple[str, int, str]]]) -> bool:
    """Each label was found at most once, and exactly one price (total or per person) was found."""
    return not any(len(values) > 1 for values in found.values()) and len(found["total"]) + len(found["per_person"]) == 1


def _terms_unclear(one: dict[str, str], price: tuple[Decimal, str] | None, fee: tuple[Decimal, str] | None, until_text: str | None, until: Any) -> bool:
    """True when the price is missing, the fee is unreadable or in another currency, the date is unreadable, or both refund terms are stated."""
    return (
        price is None
        or ("fee" in one and (fee is None or fee[1] != price[1]))
        or bool(until_text and until is None)
        or ("free_until" in one and "refund_until" in one)
    )


def travel_paper(source_id: str, version: str, name: str, text: str) -> tuple[str, dict[str, Any] | None] | None:
    """(kind, facts) for a travel quote or booking confirmation; facts is None when it does not state one clear price; None for other documents."""
    kind = _travel_kind(text)
    if kind is None:
        return None
    found = _travel_labels(text)
    terms = _travel_terms(found)
    if terms is None:
        return kind, None
    one, price, fee, until = terms
    refundable = one.get("refundable", "").strip().casefold()
    used = sorted({(values[0][1], _clean(values[0][2], 200)) for values in found.values() if values})
    return kind, {
        "source_id": source_id,
        "version": version,
        "name": _clean(name) or "Checked scan",
        "kind": kind,
        "provider": _clean(one.get("provider", "")),
        "reference": _clean(one.get("reference", "")),
        "currency": price[1],
        "stated": str(price[0]),
        "per_person": "per_person" in one,
        "refund_until": until or "",
        "free_until": "free_until" in one,
        "cancel_fee": None if fee is None else str(fee[0]),
        "nonrefundable": refundable in ("no", "non-refundable", "nonrefundable", "not refundable"),
        "lines": [{"number": number, "text": line} for number, line in used],
    }


def _cancellation(facts: dict[str, Any], total: Decimal, cancel_on: str) -> tuple[str, str | None, str | None]:
    """(status, refund, loss) if cancelled on that day, only from what the document states."""
    if facts["nonrefundable"]:
        return "nonrefundable", "0", str(total)
    if facts["refund_until"]:
        if date.fromisoformat(cancel_on) > date.fromisoformat(facts["refund_until"]):
            return "window_passed", None, None
        fee = Decimal(facts["cancel_fee"]) if facts["cancel_fee"] is not None else (Decimal(0) if facts["free_until"] else None)
        if fee is not None and fee <= total:
            return "refundable", str(total - fee), str(fee)
    return "unknown", None, None


def travel_evidence(sources: Iterable[tuple[str, str, str, str]], travellers: int, cancel_on: str | None) -> dict[str, Any]:
    """Exact cost and refund figures of the owner's travel documents under their editable assumptions. Currencies are never added or compared."""
    quotes: list[dict[str, Any]] = []
    unread: list[dict[str, str]] = []
    for source_id, version, name, text in sources:
        read = travel_paper(source_id, version, name, text)
        if read is None:
            continue
        kind, facts = read
        if facts is None:
            unread.append({"source_id": source_id, "name": _clean(name) or "Checked scan", "kind": kind})
            continue
        total = Decimal(facts["stated"]) * (travellers if facts["per_person"] else 1)
        status, refund, loss = _cancellation(facts, total, cancel_on) if cancel_on else ("not_asked", None, None)
        del facts["free_until"], facts["nonrefundable"], facts["cancel_fee"]
        quotes.append(facts | {"total": str(total), "cancellation": status, "refund": refund, "loss": loss})
    lowest = []
    for currency in sorted({q["currency"] for q in quotes if q["kind"] == "quote"}):
        same = [q for q in quotes if q["currency"] == currency and q["kind"] == "quote"]
        least = min(Decimal(q["total"]) for q in same)
        lowest += [q["source_id"] for q in same if len(same) > 1 and Decimal(q["total"]) == least]
    return {"travellers": travellers, "quotes": quotes, "unread": unread, "lowest_ids": lowest, "computed_by_code": True}
