"""Exact Finance calculations by code (Stage 5; G-021: the local model may read authorised Finance data, but every figure it is given or may state is computed and checked here, never by the model).

Recorded money is `Decimal` with up to six supplied places (no float anywhere). Every aggregate is computed twice by independent routes (Decimal sums, and integer micros) and `summary_records` refuses to emit a
figure when the two disagree. A summary is itself a Finance record whose note lists the ids of every input, so a citation of it leads to its inputs, and `verify_summary` recomputes it from them.
Percentages are rounded half-up to one place and labelled as rounded; they are never presented as exact. Nothing here moves money or reaches a network.
"""

from __future__ import annotations

import hashlib
import json
import re
from calendar import monthrange
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Any

from .legacy_statement_links import statement_members_digest
from .records import Record
from .rules import load_rules

DAY_LENGTH = 10
MONEY_DOMAIN = next(
    name for name, schema in load_rules().raw["records"].items() if schema.get("money")
)  # the one domain whose records carry money: named by the policy data, not here
CENT = Decimal("0.01")
RECORDED_PRECISION = 6
RECORDED_SCALE = 10**RECORDED_PRECISION
ONE_PLACE = Decimal("0.1")
SUMMARY_PREFIX = "sum-"
_MANUAL_PLAN_ID = re.compile(r"^manual-fin-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
TRANSACTION_KINDS = ("expense", "income")  # the Finance records that are money moving; budgets, payslips, goals and statements are not added to them
DUPLICATE_OF = "duplicate_of"  # set by the owner on a transaction they confirmed is another record imported twice: kept, never counted again


class CalcError(ValueError):
    """A calculation that cannot be trusted. Carries a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Tx:
    """A bank transaction used for finance calculations: its record ID, date, amount and category."""

    record_id: str
    day: str  # YYYY-MM-DD
    amount: Decimal
    kind: str  # expense | income
    category: str
    merchant: str
    currency: str = ""  # ISO 4217; amounts of different currencies are never added together
    duplicate_of: str = ""  # the record this one repeats, as the owner confirmed (UC-L23)

    @property
    def identity(self) -> tuple[str, Decimal, str, str, str]:
        """What two records of the same transaction share: day, exact amount, currency, kind and the merchant without case or spacing."""
        return (self.day, self.amount, self.currency, self.kind, " ".join(self.merchant.casefold().split()))

    @property
    def month(self) -> str:
        """Return the year and month of the transaction as YYYY-MM text."""
        return self.day[:7]

    @property
    def micros(self) -> int:
        """Return the transaction amount in exact integer micro-units."""
        return _integer_micros(self.amount)


def transactions(records: Iterable[Record]) -> list[Tx]:
    """The transactions every figure is computed from: each counted once. A record the owner confirmed as a duplicate of another is kept in the
    store but left out here; a duplicate mark that does not name a counted record with the same day, amount, currency, kind and merchant is not
    trusted, and the calculation refuses (`bad_duplicate`) rather than guess which figure is right (UC-L23)."""
    every = all_transactions(records)
    counted = {t.record_id: t for t in every if not t.duplicate_of}
    for t in every:
        if t.duplicate_of:
            original = counted.get(t.duplicate_of)
            if original is None or original.identity != t.identity:
                raise CalcError("bad_duplicate")
    return [t for t in every if not t.duplicate_of]


def all_transactions(records: Iterable[Record]) -> list[Tx]:
    """Count an identical repetition of one stable identity once. Conflicting versions are not reconciled by guessing."""
    unique: dict[str, Tx] = {}
    for r in records:
        if r.domain != MONEY_DOMAIN or r.record_id.startswith(SUMMARY_PREFIX):
            continue  # a summary is derived: it never feeds another summary
        if r.fields.get("kind") not in TRANSACTION_KINDS:
            continue  # a budget, payslip, goal or statement is Finance data, not a transaction: it is never added to spending or income
        day = r.date[:10]
        if len(day) != DAY_LENGTH or day[4] != "-" or day[7] != "-":
            raise CalcError("bad_date")
        transaction = Tx(
            r.record_id,
            day,
            Decimal(r.fields["amount"]),
            r.fields["kind"],
            r.fields.get("category", "uncategorised") or "uncategorised",
            r.fields.get("merchant", ""),
            r.fields.get("currency", ""),
            r.fields.get(DUPLICATE_OF, "") or "",
        )
        previous = unique.get(transaction.record_id)
        if previous is not None and previous != transaction:
            raise CalcError("conflicting_transaction_versions")
        unique[transaction.record_id] = transaction
    return list(unique.values())


def possible_duplicates(txs: Iterable[Tx]) -> list[list[str]]:
    """Groups of counted transactions that look like one transaction recorded more than once (same day, exact amount, currency, kind and merchant).
    They are reported, never removed: two equal purchases on one day are real, so only the owner can confirm a duplicate."""
    groups: dict[tuple[str, Decimal, str, str, str], list[str]] = defaultdict(list)
    for t in txs:
        if not t.duplicate_of:
            groups[t.identity].append(t.record_id)
    return sorted(sorted(ids) for ids in groups.values() if len(ids) > 1)


DUPLICATE_VIEW_LIMIT = 100
_RECORD_ID = re.compile(r"[A-Za-z0-9._-]{1,120}")
_VIEW_AMOUNT = re.compile(r"-?[0-9]{1,20}(\.[0-9]{1,12})?")


def duplicate_view(records: Iterable[Record]) -> dict[str, list[dict[str, str]]]:
    """UC-L23: what the owner needs to confirm a duplicate and to see it afterwards: each confirmed repeat (with the record it repeats), that original,
    and each look-alike still counted. Empty when there is neither. A record that does not fit the contract is left out, never guessed."""
    every = all_transactions(records)
    wanted = {identity for group in possible_duplicates(every) for identity in group}
    wanted |= {identity for t in every if t.duplicate_of for identity in (t.record_id, t.duplicate_of)}
    rows = []
    for t in sorted((t for t in every if t.record_id in wanted), key=lambda t: (t.identity, t.record_id)):
        amount = format(t.amount, "f")
        if not _RECORD_ID.fullmatch(t.record_id) or not _VIEW_AMOUNT.fullmatch(amount):
            continue
        row = {
            "record_id": t.record_id,
            "date": t.day,
            "amount": amount,
            "currency": t.currency if re.fullmatch(r"[A-Z]{3}", t.currency) else "",
            "description": "".join(c for c in t.merchant if c >= " ")[:120],
        }
        if t.duplicate_of and _RECORD_ID.fullmatch(t.duplicate_of):
            row["duplicate_of"] = t.duplicate_of
        rows.append(row)
    return {"duplicate_records": rows[:DUPLICATE_VIEW_LIMIT]} if rows else {}


@dataclass(frozen=True)
class CountedTotal:
    """A total of counted transactions with its duplicate warning: the exact sum (every look-alike still counted), a status (`clear` or `possible_duplicates`)
    and the record ids of each look-alike group. The originals are never removed or merged here (UC-L23)."""

    amount: Decimal
    status: str
    duplicate_groups: tuple[tuple[str, ...], ...]


def counted_total(txs: Iterable[Tx]) -> CountedTotal:
    """Total the transactions while flagging groups of transactions that may be duplicates."""
    items = list(txs)
    groups = possible_duplicates(items)
    return CountedTotal(total(items), "possible_duplicates" if groups else "clear", tuple(tuple(g) for g in groups))


def _decimal_sum(values: Iterable[Decimal]) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 40
        return recorded_money(sum(values, start=Decimal("0.00")))


def _integer_micros(amount: Decimal) -> int:
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -RECORDED_PRECISION:
        raise CalcError("bad_amount")
    numerator, denominator = amount.as_integer_ratio()
    if RECORDED_SCALE % denominator:
        raise CalcError("bad_amount")
    return numerator * (RECORDED_SCALE // denominator)


def _from_micros(micros: int) -> Decimal:
    return Decimal(micros).scaleb(-RECORDED_PRECISION)


def _minor_sum(values: Iterable[int]) -> Decimal:
    return (Decimal(sum(values)) / 100).quantize(CENT)


def total(txs: Iterable[Tx]) -> Decimal:
    """The sum of the amounts, computed by two routes that must agree."""
    items = list(txs)
    if len({t.currency for t in items}) > 1:
        raise CalcError("mixed_currency")  # no sum, share or percentage across currencies without an explicit, sourced conversion (there is none)
    by_decimal, by_minor = _decimal_sum(t.amount for t in items), _from_micros(sum(t.micros for t in items))
    if by_decimal != by_minor:
        raise CalcError("sums_disagree")
    return by_decimal


def by_month(txs: Iterable[Tx], kind: str = "expense") -> dict[str, Decimal]:
    """Total the transactions for each month of the given kind."""
    groups: dict[str, list[Tx]] = defaultdict(list)
    for t in txs:
        if t.kind == kind:
            groups[t.month].append(t)
    return {m: total(v) for m, v in sorted(groups.items())}


def by_category(txs: Iterable[Tx], month: str, kind: str = "expense") -> dict[str, Decimal]:
    """Total the transactions of one month for each category of the given kind."""
    groups: dict[str, list[Tx]] = defaultdict(list)
    for t in txs:
        if t.kind == kind and t.month == month:
            groups[t.category].append(t)
    return {c: total(v) for c, v in sorted(groups.items())}


UNCATEGORISED = "uncategorised"  # the category a transaction without one is given (not a category: the donut leaves it out)
CATEGORY_ROWS = 12  # the donut shows at most this many categories; the total still counts every categorised expense


def category_view(txs: Iterable[Tx], month: str) -> dict[str, Any]:
    """Categorised expenses of one month: each category's exact total, largest first, and the exact total of all categorised expenses. Empty when none is categorised."""
    totals = {c: t for c, t in by_category(txs, month).items() if c and c != UNCATEGORISED}
    if not totals:
        return {}
    rows = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return {
        "rows": [{"category": c[:120], "total": str(t)} for c, t in rows[:CATEGORY_ROWS]],
        "more": len(rows) > CATEGORY_ROWS,
        "total": str(sum(totals.values(), Decimal(0))),
    }


def month_end_projection(statements: Iterable[Mapping[str, Any]], bills: Iterable[Mapping[str, Any]], today: date, currency: str) -> dict[str, Any]:
    """The balance expected at the end of this month: the latest stated closing balance in one currency, less the planned bills in that currency that fall
    after its date and up to the month end. Only with both a stated balance and planned bills; a bill already matched to a payment is not counted again."""
    stated = [s for s in statements if s.get("currency") == currency and s.get("closing") is not None and s.get("period_end")]
    if not stated:
        return {}
    latest = max(stated, key=lambda s: str(s["period_end"]))
    as_of = str(latest["period_end"])[:DAY_LENGTH]
    last_day = monthrange(today.year, today.month)[1]
    month_end = date(today.year, today.month, last_day).isoformat()
    due = [
        b for b in bills if b.get("currency") == currency and "matching_expense_id" not in b and as_of < str(b.get("due_date", ""))[:DAY_LENGTH] <= month_end
    ]
    if not due:
        return {}
    balance = Decimal(str(latest["closing"]))
    owed = sum((abs(Decimal(str(b["amount"]))) for b in due), Decimal(0))
    return {
        "currency": currency,
        "as_of": as_of,
        "balance": f"{balance:.2f}",
        "bills_due": f"{owed:.2f}",
        "bill_count": len(due),
        "month_end": month_end,
        "projected": f"{balance - owed:.2f}",
    }


def previous_month(month: str) -> str:
    """Return the month before a YYYY-MM month text."""
    year, m = int(month[:4]), int(month[5:7])
    return f"{year - 1}-12" if m == 1 else f"{year}-{m - 1:02d}"


@dataclass(frozen=True)
class Change:
    """The change between two totals: the previous and the current amount."""

    previous: Decimal
    current: Decimal
    delta: Decimal  # exact
    percent: Decimal | None  # rounded half-up to one place; None when the previous month was zero (no percentage exists)


def month_over_month(txs: Iterable[Tx], month: str, category: str | None = None, kind: str = "expense") -> Change:
    """Compare a month's total with the month before it, optionally for one category."""
    items = [t for t in txs if t.kind == kind and (category is None or t.category == category) and t.month in (month, previous_month(month))]
    if len({t.currency for t in items}) > 1:
        raise CalcError("mixed_currency")
    now, before = total(t for t in items if t.month == month), total(t for t in items if t.month == previous_month(month))
    delta = recorded_money(now - before)
    percent = None if before == 0 else (delta / before * 100).quantize(ONE_PLACE, rounding=ROUND_HALF_UP)
    return Change(before, now, delta, percent)


def recurring(txs: Iterable[Tx], min_months: int = 3) -> list[tuple[str, Decimal, list[str]]]:
    """Charges from the same merchant for the same amount in at least `min_months` CONSECUTIVE months, oldest month first."""
    seen: dict[tuple[str, Decimal], set[str]] = defaultdict(set)
    for t in txs:
        if t.kind == "expense" and t.merchant:
            seen[(t.merchant, t.amount)].add(t.month)
    found = []
    for (merchant, amount), months in sorted(seen.items()):
        run: list[str] = []
        best: list[str] = []
        for m in sorted(months):
            run = [*run, m] if run and previous_month(m) == run[-1] else [m]
            best = run if len(run) > len(best) else best
        if len(best) >= min_months:
            found.append((merchant, amount, best))
    return found


_RECURRING_MONTHS = 3
_RECURRING_LIMIT = 20
_RECURRING_REFERENCES = 36


def recent_monthly_charges(txs: Iterable[Tx]) -> dict[str, Any]:
    """Reported patterns, not predicted bills: exactly one matching payment per observed month, same exact unit and payee."""
    groups: dict[tuple[str, str, Decimal], dict[str, list[Tx]]] = defaultdict(lambda: defaultdict(list))
    for tx in txs:
        merchant = "".join(c if c.isprintable() else " " for c in tx.merchant)
        merchant = " ".join(merchant.split())
        if tx.kind == "expense" and merchant and tx.currency:
            groups[(tx.currency, merchant, tx.amount)][tx.month].append(tx)
    rows = []
    for (currency, merchant, amount), monthly in groups.items():
        payments: list[Tx] = []
        last_month = ""
        for month, matches in sorted(monthly.items()):
            if len(matches) != 1:
                payments, last_month = [], ""
                continue
            if last_month != previous_month(month):
                payments = []
            payments.append(matches[0])
            last_month = month
        if len(payments) >= _RECURRING_MONTHS:
            rows.append(
                {
                    "merchant": merchant[:120],
                    "currency": currency,
                    "amount": str(amount),
                    "first_day": payments[0].day,
                    "last_day": payments[-1].day,
                    "months": len(payments),
                    "record_ids": [tx.record_id for tx in payments[-_RECURRING_REFERENCES:]],
                }
            )
    if not rows:
        return {}
    rows.sort(key=lambda row: (row["last_day"], row["currency"], row["merchant"], row["amount"]), reverse=True)
    return {"recurring_charges": rows[:_RECURRING_LIMIT], "more_recurring_charges": len(rows) > _RECURRING_LIMIT}


_EXPENSE_REF = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _bill_key(row: Record) -> tuple[str, Decimal, str, str, str]:
    merchant = " ".join(row.fields.get("merchant", row.title).casefold().split())
    return (row.date[:DAY_LENGTH], Decimal(row.fields["amount"]), row.fields["currency"], "expense", merchant)


def _bill_match(matches: list[Tx], plans: int) -> dict[str, str]:
    if not matches:
        return {}
    if len(matches) != 1 or plans != 1:
        return {"expense_match": "ambiguous"}
    expense = matches[0]
    if not _EXPENSE_REF.fullmatch(expense.record_id):
        return {}
    return {
        "expense_match": "unique",
        "matching_expense_id": expense.record_id,
        "matching_expense_merchant": expense.merchant[:120],
        "matching_expense_category": expense.category[:120],
    }


def _bill_payment(record: Record, match: dict[str, str], links: Mapping[str, tuple[str | None, int]], grant: str | None) -> dict[str, str]:
    if grant is None or not _MANUAL_PLAN_ID.fullmatch(record.record_id):
        return {}
    saved, revision = links.get(record.record_id, (None, 0))
    candidate = match.get("matching_expense_id")
    if saved is None and candidate is None:
        return {}
    state = "confirmed" if saved is not None and saved == candidate else ("needs_review" if saved else "not_confirmed")
    stamp = [grant, record.record_id, record.date, record.title, dict(record.fields), saved, revision, match]
    token = hashlib.sha256(json.dumps(stamp, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return {"payment_state": state, "payment_review": token}


def matching_bills(records: Iterable[Record], txs: Iterable[Tx]) -> list[tuple[Record, dict[str, str]]]:
    """Pair the records that look like bills with the transactions that match them."""
    rows = sorted(
        (record for record in records if record.domain == MONEY_DOMAIN and record.fields.get("kind") == "planned_bill"),
        key=lambda record: (record.date, record.record_id),
    )
    if not rows:
        return []
    plans = Counter(_bill_key(row) for row in rows)
    expenses: dict[tuple[str, Decimal, str, str, str], list[Tx]] = defaultdict(list)
    for tx in txs:
        if tx.kind == "expense" and tx.merchant and not tx.duplicate_of:
            expenses[tx.identity].append(tx)
    return [(row, _bill_match(expenses[key], plans[key])) for row in rows for key in [_bill_key(row)]]


def currently_confirmed_bills(records: Iterable[Record], txs: Iterable[Tx], links: Mapping[str, tuple[str | None, int]]) -> set[str]:
    """Return the bills that are currently confirmed by a link to an expense."""
    confirmed = {item: expense for item, (expense, _) in links.items() if expense is not None}
    return {
        row.record_id
        for row, match in matching_bills(records, txs)
        if row.record_id in confirmed and confirmed[row.record_id] == match.get("matching_expense_id")
    }


def planned_bills(
    records: Iterable[Record], txs: Iterable[Tx] = (), *, links: Mapping[str, tuple[str | None, int]] | None = None, grant: str | None = None
) -> dict[str, Any]:
    """Owner plans stay separate from payments; an exact recorded expense is only a candidate."""
    rows = matching_bills(records, txs)
    if not rows:
        return {}
    return {
        "planned_bills": [
            {
                "description": row.title[:120],
                "due_date": row.date[:DAY_LENGTH],
                "amount": row.fields["amount"],
                "currency": row.fields["currency"],
                **({"plan_id": row.record_id} if _MANUAL_PLAN_ID.fullmatch(row.record_id) else {"record_id": row.record_id}),  # the plan's own source record
                **match,
                **_bill_payment(row, match, links or {}, grant),
            }
            for row, match in rows[:_RECURRING_LIMIT]
        ],
        "more_planned_bills": len(rows) > _RECURRING_LIMIT,
    }


UNUSUAL_FACTOR = Decimal(3)
UNUSUAL_HISTORY = 3


@dataclass(frozen=True)
class Unusual:
    """An unusual transaction that is flagged for review: its record ID, date and reason."""

    record_id: str
    day: str
    category: str
    currency: str
    amount: Decimal
    typical: Decimal  # the exact median of the earlier expenses it is compared with


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2  # exact: two-place amounts halve exactly


def unusual(txs: Iterable[Tx], factor: Decimal = UNUSUAL_FACTOR, history: int = UNUSUAL_HISTORY) -> list[Unusual]:
    """Expenses more than `factor` times the median of the EARLIER expenses in the same currency and category, once at least `history` of them
    exist (S6-X09, S5-X02): computed by code, in exact decimals, oldest first. A first purchase is never unusual: there is nothing to compare it with.
    Reported for the owner; nothing is hidden, moved or changed."""
    seen: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    found = []
    for t in sorted((t for t in txs if t.kind == "expense"), key=lambda t: (t.day, t.record_id)):
        earlier = seen[(t.currency, t.category)]
        if len(earlier) >= history:
            typical = _median(earlier)
            if t.amount > typical * factor:
                found.append(Unusual(t.record_id, t.day, t.category, t.currency, t.amount, typical))
        earlier.append(t.amount)
    return found


def budget_variance(txs: Iterable[Tx], month: str, budgets: Mapping[str, Decimal]) -> dict[str, tuple[Decimal, Decimal, Decimal]]:
    """Per budgeted category: (spent, budget, variance = budget - spent). Positive variance means under budget."""
    spent = by_category(txs, month)
    return {c: (spent.get(c, Decimal("0.00")), b, recorded_money(b - spent.get(c, Decimal("0.00")))) for c, b in sorted(budgets.items())}


def cash_flow(txs: Iterable[Tx], month: str) -> tuple[Decimal, Decimal, Decimal]:
    """Return the money in, the money out and the net cash flow for one month."""
    items = [t for t in txs if t.month == month]
    if len({t.currency for t in items}) > 1:
        raise CalcError("mixed_currency")
    income, expense = by_month(items, "income").get(month, Decimal("0.00")), by_month(items, "expense").get(month, Decimal("0.00"))
    return income, expense, recorded_money(income - expense)


def currencies(txs: Iterable[Tx]) -> list[str]:
    """Return the sorted currency codes used by the transactions."""
    return sorted({t.currency for t in txs})


def only(txs: Iterable[Tx], currency: str) -> list[Tx]:
    """The transactions in one currency: the way to ask any aggregate question of mixed data."""
    return [t for t in txs if t.currency == currency]


def summary_records(records: Iterable[Record]) -> list[Record]:
    """Per currency, month and category: one Finance record stating the exact total in THAT currency, with the ids of every input, so a citation of the total leads to the transactions it is made of. A
    currency is never assumed or relabelled. The legacy id (no suffix) is kept for EUR; any other currency adds its code to the id."""
    items = [r for r in records if r.domain == MONEY_DOMAIN and not r.record_id.startswith(SUMMARY_PREFIX)]
    txs = transactions(items)
    inputs: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for t in txs:
        if t.kind == "expense":
            inputs[(t.currency, t.month, t.category)].append(t.record_id)
    out = []
    for currency, month in sorted({(c, m) for c, m, _ in inputs}):
        for category, amount in by_category(only(txs, currency), month).items():
            ids = sorted(inputs[(currency, month, category)])
            suffix = "" if currency == "EUR" else f"-{currency}"
            out.append(
                Record(
                    f"{SUMMARY_PREFIX}{month}-{category}{suffix}".replace(" ", "-"),
                    MONEY_DOMAIN,
                    f"{month}-28",
                    f"Total {category} {month}",
                    {
                        "amount": str(amount),
                        "currency": currency,
                        "kind": "expense",
                        "category": category,
                        "note": f"computed by code from {len(ids)} transactions: {', '.join(ids)}",
                    },
                )
            )
    return out


MONTHS_WRITTEN = 13  # this month and the year before it


def month_figures(records: Iterable[Record]) -> list[tuple[str, str, str]]:
    """(month and currency, last day counted, words): what was spent and received in each of the latest months, for the chat to read. Every
    figure is computed here from the counted transactions of that month in one currency; nothing is estimated or converted."""
    txs = transactions(records)
    months = sorted({t.month for t in txs}, reverse=True)[:MONTHS_WRITTEN]
    out = []
    for month, currency in sorted({(t.month, t.currency) for t in txs if t.month in months}, reverse=True):
        mine = only((t for t in txs if t.month == month), currency)
        spent, received = ([t for t in mine if t.kind == kind] for kind in TRANSACTION_KINDS)
        name = date.fromisoformat(f"{month}-01").strftime("%B %Y")
        lines = [f"What you spend and earn in a month, for {name} ({month}): how much in total, added up by Atlas from every payment on record."]
        if spent:
            lines.append(f"Total spending: you spent {currency} {total(spent):,.2f} in {name} ({len(spent)} payments).")
            largest = sorted(by_category(spent, month).items(), key=lambda row: (-row[1], row[0]))
            lines += [f"Spending on {category} in {name}: {currency} {amount:,.2f}." for category, amount in largest[:CATEGORY_ROWS]]
        if received:
            lines.append(f"Total income: you received {currency} {total(received):,.2f} in {name}.")
        out.append((f"{month}-{currency}", max(t.day for t in mine), "\n".join(lines)))
    return out


def verify_summary(summary: Record, records: Iterable[Record]) -> bool:
    """Recompute a summary from the transactions it names and compare. False means the figure must not be shown."""
    note = summary.fields.get("note", "")
    if not summary.record_id.startswith(SUMMARY_PREFIX) or "computed by code from" not in note:
        return False
    caption, separator, listed = note.partition(":")
    named = [part.strip() for part in listed.split(",")]
    if not separator or len(set(named)) != len(named) or caption != f"computed by code from {len(named)} transactions":
        return False
    try:
        index = {t.record_id: t for t in transactions(records)}  # a confirmed duplicate is not a counted input
    except CalcError:
        return False
    if any(i not in index for i in named):
        return False
    month, category = summary.date[:7], summary.fields.get("category", "")
    parts = [index[i] for i in named]
    if any(t.month != month or t.category != category or t.kind != "expense" or t.currency != summary.fields.get("currency", "") for t in parts):
        return False
    return total(parts) == Decimal(summary.fields["amount"])


_MONTH_LENGTH = 7


def _day_or_error(text: str) -> str:
    if len(text) != DAY_LENGTH or text[4] != "-" or text[7] != "-" or not (text[:4] + text[5:7] + text[8:]).isdigit():
        raise CalcError("bad_period")
    try:
        if date.fromisoformat(text).isoformat() != text:
            raise ValueError
    except ValueError:
        raise CalcError("bad_period") from None
    return text


def recorded_money(value: object) -> Decimal:
    """Preserve exact recorded precision while keeping legacy two-place presentation for shorter values."""
    if isinstance(value, bool) or not isinstance(value, Decimal | int | str):
        raise CalcError("not_exact")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount.adjusted() > 19:  # noqa: PLR2004 - aggregate integrity bound
            raise CalcError("bad_amount")
        micros = _integer_micros(amount)
        out = _from_micros(micros)
        scale = next((places for places in range(2, RECORDED_PRECISION + 1) if micros % 10 ** (RECORDED_PRECISION - places) == 0), RECORDED_PRECISION)
        return out.quantize(Decimal(1).scaleb(-scale))
    except (InvalidOperation, OverflowError, ValueError):
        raise CalcError("bad_amount") from None


def exact_money(value: object) -> Decimal:
    """A money input as an exact Decimal with two places: a Decimal, an int or the text of one, never a float, and never more than two places (nothing is silently rounded)."""
    if isinstance(value, bool) or not isinstance(value, Decimal | int | str):
        raise CalcError("not_exact")  # a float (or anything else) is refused, not converted
    try:
        d = Decimal(value)
        if not d.is_finite() or d != d.quantize(CENT):
            raise CalcError("bad_amount")
        return d.quantize(CENT)
    except InvalidOperation:
        raise CalcError("bad_amount") from None


@dataclass(frozen=True)
class StatementCheck:
    """A statement period reconciled by code: the stated opening balance plus the income less the expenses recorded in the period, against the stated closing balance."""

    start: str
    end: str
    currency: str
    opening: Decimal
    closing: Decimal  # as the statement states it
    income: Decimal
    expenses: Decimal
    computed_closing: Decimal
    difference: Decimal  # closing - computed_closing, exact; zero when matched
    transaction_ids: tuple[str, ...]  # every transaction in the period and currency, oldest first
    statement_id: str | None = None  # source of the stated figures, when taken from a saved statement
    archive_membership_verified: bool = False

    @property
    def matched(self) -> bool:
        """Report whether the reconciliation difference is exactly zero."""
        return self.difference == 0


def reconcile_statement(txs: Iterable[Tx], start: str, end: str, opening: object, closing: object, currency: str) -> StatementCheck:
    """Opening + income - expenses over [start, end] (both days included) in ONE currency, against the stated closing balance: matched, or the exact difference and the transactions it is made of.
    Computed by two routes (Decimal sums and integer minor units) that must agree. Another currency's transactions are never added in."""
    start, end = _day_or_error(start), _day_or_error(end)
    if end < start:
        raise CalcError("bad_period")
    open_, close = recorded_money(opening), recorded_money(closing)
    inside = sorted((t for t in txs if t.currency == currency and start <= t.day <= end), key=lambda t: (t.day, t.record_id))
    income, expenses = total(t for t in inside if t.kind == "income"), total(t for t in inside if t.kind == "expense")
    computed = recorded_money(open_ + income - expenses)
    by_minor = _integer_micros(open_) + sum(t.micros for t in inside if t.kind == "income") - sum(t.micros for t in inside if t.kind == "expense")
    if _from_micros(by_minor) != computed:
        raise CalcError("sums_disagree")
    return StatementCheck(start, end, currency, open_, close, income, expenses, computed, recorded_money(close - computed), tuple(t.record_id for t in inside))


def _archived_statement_transactions(statement: Record, rows: list[Record]) -> list[Tx]:
    fields = statement.fields
    if str(len(rows)) != fields.get("legacy_statement_row_count") or not rows or len({row.record_id for row in rows}) != len(rows):
        return []
    if statement_members_digest(rows) != fields.get("legacy_statement_members_sha256"):
        return []
    eligible: list[Tx] = []
    for row in rows:
        detail = row.fields
        direction = detail.get("legacy_direction", detail.get("kind", ""))
        currency = detail["currency"]
        if direction not in TRANSACTION_KINDS or currency != fields["currency"] or not fields["period_start"] <= row.date <= fields["period_end"]:
            return []
        eligible.append(Tx(row.record_id, row.date, recorded_money(detail["amount"]), direction, "", "", currency))
    return eligible


def statement_checks(records: Iterable[Record], txs: Iterable[Tx]) -> list[StatementCheck]:
    """Every Finance statement record (a period with a stated opening and closing balance, e.g. migrated from the legacy app) reconciled against the counted transactions, oldest period first."""
    items = list(txs)
    found = []
    saved = list(records)
    members: dict[str, list[Record]] = defaultdict(list)
    for row in saved:
        if row.domain == MONEY_DOMAIN and (identity := row.fields.get("legacy_statement_ref")):
            members[identity].append(row)
    for r in saved:
        if r.domain == MONEY_DOMAIN and r.fields.get("kind") == "statement":
            fields = r.fields
            archived = r.record_id.startswith("legacy-stmt-")
            # Never compare an old account statement to coincidentally matching global totals.
            eligible = _archived_statement_transactions(r, members.get(r.record_id, [])) if archived else items
            check = reconcile_statement(
                eligible, fields.get("period_start", ""), fields.get("period_end", ""), fields.get("opening", ""), fields["amount"], fields["currency"]
            )
            found.append(replace(check, statement_id=r.record_id, archive_membership_verified=archived and bool(eligible)))
    return sorted(found, key=lambda c: (c.end, c.start, c.currency))


@dataclass(frozen=True)
class BudgetLine:
    """One budget line for a month and category: its planned and actual amounts."""

    month: str
    category: str
    currency: str
    budget: Decimal
    spent: Decimal
    variance: Decimal  # budget - spent, exact: positive is under budget, negative over

    @property
    def state(self) -> str:
        """Return whether the budget line is under, over or on budget."""
        return "under" if self.variance > 0 else "over" if self.variance < 0 else "on"


def budget_lines(records: Iterable[Record], txs: Iterable[Tx], month: str) -> list[BudgetLine]:
    """The month's spending per budgeted category against the owner's monthly budget records (e.g. migrated from the legacy app), in each budget's own currency, exactly. Two budgets for one
    category and currency are refused (`duplicate_budget`): which one holds is the owner's decision, never guessed."""
    if len(month) != _MONTH_LENGTH or month[4] != "-" or not (month[:4] + month[5:]).isdigit():
        raise CalcError("bad_period")
    budgets: dict[str, dict[str, Decimal]] = defaultdict(dict)
    for r in records:
        if r.domain == MONEY_DOMAIN and r.fields.get("kind") == "budget":
            category = r.fields.get("category", "uncategorised") or "uncategorised"
            if category in budgets[r.fields["currency"]]:
                raise CalcError("duplicate_budget")
            budgets[r.fields["currency"]][category] = recorded_money(r.fields["amount"])
    items = list(txs)
    lines = []
    for currency in sorted(budgets):
        for category, (spent, budget, variance) in budget_variance(only(items, currency), month, budgets[currency]).items():
            lines.append(BudgetLine(month, category, currency, budget, spent, variance))
    return lines


@dataclass(frozen=True)
class Instalment:
    """One instalment of a loan: its number and payment amount."""

    number: int
    payment: Decimal
    interest: Decimal
    principal: Decimal
    balance: Decimal  # what is still owed after this payment


@dataclass(frozen=True)
class Schedule:
    """A fixed-rate loan repaid monthly (an annuity). The nominal annual rate is divided by twelve; each period's interest is the balance times that rate, rounded half-up to the cent in that period;
    the level payment is the exact annuity payment rounded half-up to the cent, and the last payment is whatever settles the balance exactly (so it can differ from the others by a few cents)."""

    principal: Decimal
    annual_rate: Decimal  # percent, nominal
    payment: Decimal  # the level payment
    instalments: tuple[Instalment, ...]
    total_interest: Decimal
    total_paid: Decimal
    rounding: str = "half_up_cent_per_period_last_payment_settles"


MAX_MONTHS = 1200
MAX_RATE = Decimal(100)


def _loan_terms(principal: object, annual_rate_percent: object, months: int) -> tuple[Decimal, Decimal]:
    """The checked loan amount and annual rate, in that order of checks; any value outside the reviewed bounds is refused."""
    loan = exact_money(principal)
    if isinstance(annual_rate_percent, bool) or not isinstance(annual_rate_percent, Decimal | int | str):
        raise CalcError("not_exact")
    try:
        rate = Decimal(annual_rate_percent)
    except InvalidOperation:
        raise CalcError("bad_rate") from None
    if loan <= 0:
        raise CalcError("bad_amount")
    if not rate.is_finite() or rate < 0 or rate > MAX_RATE:
        raise CalcError("bad_rate")
    if isinstance(months, bool) or not isinstance(months, int) or not 1 <= months <= MAX_MONTHS:
        raise CalcError("bad_term")
    return loan, rate


def _schedule_rows(loan: Decimal, monthly: Decimal, payment: Decimal, months: int) -> tuple[list[Instalment], Decimal]:
    """Every period's instalment, stopping early once the balance is exactly zero; returns the rows and the final balance."""
    balance, rows = loan, []
    for number in range(1, months + 1):
        interest = (balance * monthly).quantize(CENT, rounding=ROUND_HALF_UP)
        pay = (
            payment if number < months and payment < balance + interest else balance + interest
        )  # the last payment, or an earlier one that would overpay, settles exactly
        balance -= pay - interest
        rows.append(Instalment(number, pay, interest, pay - interest, balance))
        if balance == 0:
            break
    return rows, balance


def _check_schedule_sums(loan: Decimal, rows: list[Instalment], balance: Decimal) -> tuple[Decimal, Decimal]:
    """The payments add up to the principal plus the interest, by two routes, and the balance ends at zero; returns the totals."""
    total_interest, total_paid = _decimal_sum(i.interest for i in rows), _decimal_sum(i.payment for i in rows)
    if total_paid != (loan + total_interest).quantize(CENT) or _minor_sum(int(i.payment * 100) for i in rows) != total_paid or balance != 0:
        raise CalcError("sums_disagree")
    return total_interest, total_paid


def amortise(principal: object, annual_rate_percent: object, months: int) -> Schedule:
    """A loan amortisation schedule by code, in exact decimals: no float, the rounding stated and applied in every period, and the total interest the exact sum of the per-period interest.
    Checked by two routes: the payments add up to the principal plus the total interest, in Decimal and in integer minor units, and the balance ends at exactly zero."""
    loan, rate = _loan_terms(principal, annual_rate_percent, months)
    with localcontext() as ctx:
        ctx.prec = 60  # far beyond any cent that is kept: only the stated roundings below ever round
        monthly = rate / 1200
        exact_payment = loan / months if monthly == 0 else loan * monthly / (1 - (1 + monthly) ** -months)
        payment = exact_payment.quantize(CENT, rounding=ROUND_HALF_UP)
        rows, balance = _schedule_rows(loan, monthly, payment, months)
    total_interest, total_paid = _check_schedule_sums(loan, rows, balance)
    return Schedule(loan, rate, payment, tuple(rows), total_interest, total_paid)


ARCHIVE_PAGE_SIZE = 25
_ARCHIVE_KINDS = {"holdings": "historical_holding", "document_amounts": "historical_document"}
_ARCHIVE_IDS = {"holdings": r"legacy-holding-[0-9]{1,19}", "document_amounts": r"legacy-doc-[0-9a-f]{64}"}
_ARCHIVE_FIELDS = {
    "holdings": {"category": "kind", "historical_cost": "cost", "unit_price": "unit_price"},
    "document_amounts": {"archived_vat": "vat", "archived_due_date": "due_date"},
}


def _archived_rows(records: Iterable[Record], archive: str) -> list[Record]:
    by_id: dict[str, Record] = {}
    kind, identifier = _ARCHIVE_KINDS[archive], _ARCHIVE_IDS[archive]
    for record in records:
        if record.domain != MONEY_DOMAIN or record.fields.get("kind") != kind:
            continue
        if not re.fullmatch(identifier, record.record_id) or by_id.setdefault(record.record_id, record) != record:
            raise CalcError("archive_conflict")
        if archive == "holdings" and record.fields.get("category") not in {"investment", "asset", "debt"}:
            raise CalcError("archive_conflict")
    return sorted(by_id.values(), key=lambda row: (row.date, row.record_id), reverse=True)


def _archive_projection(rows: list[Record], archive: str) -> list[dict[str, str]]:
    return [
        {
            "id": row.record_id,
            "label": row.title,
            **({"date": row.date} if row.date else {}),
            **{name: row.fields[name] for name in ("amount", "currency") if name in row.fields},
            **{target: row.fields[source] for source, target in _ARCHIVE_FIELDS[archive].items() if source in row.fields},
        }
        for row in rows
    ]


def _bounded_archive(records: Iterable[Record], archive: str) -> dict[str, Any]:
    prefix = "historical_documents" if archive == "document_amounts" else "historical_holdings"
    try:
        rows = _archived_rows(records, archive)
    except CalcError:
        return {prefix + "_conflict": True}
    if not rows:
        return {}
    visible = _archive_projection(rows[:30], archive)
    return {prefix: visible, "more_" + prefix: len(rows) > len(visible), prefix + "_count": len(rows)}


def historical_holdings(records: Iterable[Record]) -> dict[str, Any]:
    """Dated legacy valuation records, never counted as cash flow or represented as live holdings."""
    return _bounded_archive(records, "holdings")


def historical_documents(records: Iterable[Record]) -> dict[str, Any]:
    """Legacy extracted amounts are archival only, not cash flow, actual receipts, or live bills."""
    return _bounded_archive(records, "document_amounts")


LIABILITY_KIND = "debt"


def liability_totals(rows: Iterable[Mapping[str, Any]], *, complete: bool) -> list[dict[str, Any]]:
    """The legacy debt records (kind `debt`) per currency, by code in exact decimals. The owed amount is the recorded amount of each
    historical record, not a live balance. A currency total is given only when every archived record is in `rows` (`complete`), so a
    total is never a partial sum; currencies are never added together."""
    by_currency: dict[str, list[Decimal]] = defaultdict(list)
    for row in rows:
        if row.get("kind") == LIABILITY_KIND:
            by_currency[str(row["currency"])].append(recorded_money(row["amount"]))
    return [
        {
            "currency": currency,
            "count": len(amounts),
            "total": str(_decimal_sum(amounts)) if complete else None,
        }
        for currency, amounts in sorted(by_currency.items())
    ]


def finance_archive_page(records: Iterable[Record], archive: str, grant: str, cursor: str | None) -> dict[str, Any]:
    """Page through the exact owner-authorized archive; never mix different grant or record snapshots."""
    try:
        rows = _archived_rows(records, archive)
    except CalcError:
        return {"state": "conflict"}
    page_size = ARCHIVE_PAGE_SIZE
    identity = [(row.record_id, row.date, row.title, sorted(row.fields.items())) for row in rows]
    fingerprint = hashlib.sha256(json.dumps([grant, archive, identity], ensure_ascii=True).encode()).hexdigest()
    offset = 0
    if cursor:
        try:
            raw_offset, observed = cursor.split(":", 1)
            offset = int(raw_offset)
        except ValueError:  # the API pattern already refuses this; a direct caller gets the same answer as a stale cursor
            return {"state": "changed"}
        if observed != fingerprint or not 0 <= offset < len(rows) or offset % page_size:
            return {"state": "changed"}
    return {
        "state": "ready",
        "archive": archive,
        "total": len(rows),
        "offset": offset,
        "rows": _archive_projection(rows[offset : offset + page_size], archive),
        "previous": f"{offset - page_size}:{fingerprint}" if offset else None,
        "next": f"{offset + page_size}:{fingerprint}" if offset + page_size < len(rows) else None,
    }


EVIDENCE_PAGE_SIZE = 25
EVIDENCE_LABEL_LIMIT = 120


def monthly_evidence(txs: Iterable[Tx], month: str, currency: str, grant: str, cursor: str | None) -> dict[str, Any]:
    """Explain one currency/month from exactly the records used by Finance totals. Nothing is written."""
    selected = sorted((tx for tx in txs if tx.currency == currency and tx.month == month), key=lambda tx: (tx.day, tx.record_id), reverse=True)
    identity = [(t.record_id, t.day, str(t.amount), t.kind, t.merchant, t.category) for t in selected]
    snapshot = hashlib.sha256(json.dumps([grant, month, currency, identity], ensure_ascii=True).encode()).hexdigest()
    offset = 0
    if cursor:
        try:
            raw_offset, expected = cursor.split(":", 1)
            offset = int(raw_offset)
        except ValueError:  # the API pattern already refuses this; a direct caller gets the same answer as a stale cursor
            return {"state": "changed"}
        if expected != snapshot or not 0 <= offset < len(selected) or offset % EVIDENCE_PAGE_SIZE:
            return {"state": "changed"}
    income, expense, net = cash_flow(selected, month)
    window = selected[offset : offset + EVIDENCE_PAGE_SIZE]
    return {
        "state": "ready",
        "currency": currency,
        "month": month,
        "count": len(selected),
        "offset": offset,
        "income": str(income),
        "expense": str(expense),
        "net": str(net),
        "rows": [
            {
                "record_id": t.record_id,
                "date": t.day,
                "amount": str(t.amount),
                "kind": t.kind,
                "payee": t.merchant[:EVIDENCE_LABEL_LIMIT],
                "category": t.category[:EVIDENCE_LABEL_LIMIT],
                "label_trimmed": any(len(label) > EVIDENCE_LABEL_LIMIT for label in (t.merchant, t.category)),
            }
            for t in window
        ],
        "next": f"{offset + EVIDENCE_PAGE_SIZE}:{snapshot}" if offset + len(window) < len(selected) else None,
        "previous": f"{max(0, offset - EVIDENCE_PAGE_SIZE)}:{snapshot}" if offset else None,
    }
