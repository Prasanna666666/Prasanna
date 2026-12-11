"""Exact Finance calculations by code (Stage 5; G-021: the local model may read authorised Finance data, but every figure it is given or may state is computed and checked here, never by the model).

All money is `Decimal` with two places (no float anywhere). Every aggregate is computed twice by independent routes (Decimal sums, and integer minor units) and `summary_records` refuses to emit a
figure when the two disagree. A summary is itself a Finance record whose note lists the ids of every input, so a citation of it leads to its inputs, and `verify_summary` recomputes it from them.
Percentages are rounded half-up to one place and labelled as rounded; they are never presented as exact. Nothing here moves money or reaches a network.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from .records import Record
from .rules import load_rules

DAY_LENGTH = 10
MONEY_DOMAIN = next(
    name for name, schema in load_rules().raw["records"].items() if schema.get("money")
)  # the one domain whose records carry money: named by the policy data, not here
CENT = Decimal("0.01")
ONE_PLACE = Decimal("0.1")
SUMMARY_PREFIX = "sum-"
TRANSACTION_KINDS = ("expense", "income")  # the Finance records that are money moving; budgets, payslips, goals and statements are not added to them
DUPLICATE_OF = "duplicate_of"  # set by the owner on a transaction they confirmed is another record imported twice: kept, never counted again


class CalcError(ValueError):
    """A calculation that cannot be trusted. Carries a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Tx:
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
        return self.day[:7]

    @property
    def minor(self) -> int:
        return int(self.amount * 100)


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
    """Every transaction record, confirmed duplicates included (what the store holds, for reconciliation and display)."""
    out = []
    for r in records:
        if r.domain != MONEY_DOMAIN or r.record_id.startswith(SUMMARY_PREFIX):
            continue  # a summary is derived: it never feeds another summary
        if r.fields.get("kind") not in TRANSACTION_KINDS:
            continue  # a budget, payslip, goal or statement is Finance data, not a transaction: it is never added to spending or income
        day = r.date[:10]
        if len(day) != DAY_LENGTH or day[4] != "-" or day[7] != "-":
            raise CalcError("bad_date")
        out.append(
            Tx(
                r.record_id,
                day,
                Decimal(r.fields["amount"]),
                r.fields["kind"],
                r.fields.get("category", "uncategorised") or "uncategorised",
                r.fields.get("merchant", ""),
                r.fields.get("currency", ""),
                r.fields.get(DUPLICATE_OF, "") or "",
            )
        )
    return out


def possible_duplicates(txs: Iterable[Tx]) -> list[list[str]]:
    """Groups of counted transactions that look like one transaction recorded more than once (same day, exact amount, currency, kind and merchant).
    They are reported, never removed: two equal purchases on one day are real, so only the owner can confirm a duplicate."""
    groups: dict[tuple[str, Decimal, str, str, str], list[str]] = defaultdict(list)
    for t in txs:
        if not t.duplicate_of:
            groups[t.identity].append(t.record_id)
    return sorted(sorted(ids) for ids in groups.values() if len(ids) > 1)


def _decimal_sum(values: Iterable[Decimal]) -> Decimal:
    total = Decimal("0.00")
    for v in values:
        total += v
    return total.quantize(CENT)


def _minor_sum(values: Iterable[int]) -> Decimal:
    return (Decimal(sum(values)) / 100).quantize(CENT)


def total(txs: Iterable[Tx]) -> Decimal:
    """The sum of the amounts, computed by two routes that must agree."""
    items = list(txs)
    if len({t.currency for t in items}) > 1:
        raise CalcError("mixed_currency")  # no sum, share or percentage across currencies without an explicit, sourced conversion (there is none)
    by_decimal, by_minor = _decimal_sum(t.amount for t in items), _minor_sum(t.minor for t in items)
    if by_decimal != by_minor:
        raise CalcError("sums_disagree")
    return by_decimal


def by_month(txs: Iterable[Tx], kind: str = "expense") -> dict[str, Decimal]:
    groups: dict[str, list[Tx]] = defaultdict(list)
    for t in txs:
        if t.kind == kind:
            groups[t.month].append(t)
    return {m: total(v) for m, v in sorted(groups.items())}


def by_category(txs: Iterable[Tx], month: str, kind: str = "expense") -> dict[str, Decimal]:
    groups: dict[str, list[Tx]] = defaultdict(list)
    for t in txs:
        if t.kind == kind and t.month == month:
            groups[t.category].append(t)
    return {c: total(v) for c, v in sorted(groups.items())}


def previous_month(month: str) -> str:
    year, m = int(month[:4]), int(month[5:7])
    return f"{year - 1}-12" if m == 1 else f"{year}-{m - 1:02d}"


@dataclass(frozen=True)
class Change:
    previous: Decimal
    current: Decimal
    delta: Decimal  # exact
    percent: Decimal | None  # rounded half-up to one place; None when the previous month was zero (no percentage exists)


def month_over_month(txs: Iterable[Tx], month: str, category: str | None = None, kind: str = "expense") -> Change:
    items = [t for t in txs if t.kind == kind and (category is None or t.category == category)]
    now, before = total(t for t in items if t.month == month), total(t for t in items if t.month == previous_month(month))
    delta = (now - before).quantize(CENT)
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


UNUSUAL_FACTOR = Decimal(3)
UNUSUAL_HISTORY = 3


@dataclass(frozen=True)
class Unusual:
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
    return {c: (spent.get(c, Decimal("0.00")), b, (b - spent.get(c, Decimal("0.00"))).quantize(CENT)) for c, b in sorted(budgets.items())}


def cash_flow(txs: Iterable[Tx], month: str) -> tuple[Decimal, Decimal, Decimal]:
    items = list(txs)
    income, expense = by_month(items, "income").get(month, Decimal("0.00")), by_month(items, "expense").get(month, Decimal("0.00"))
    return income, expense, (income - expense).quantize(CENT)


def currencies(txs: Iterable[Tx]) -> list[str]:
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


def verify_summary(summary: Record, records: Iterable[Record]) -> bool:
    """Recompute a summary from the transactions it names and compare. False means the figure must not be shown."""
    note = summary.fields.get("note", "")
    if not summary.record_id.startswith(SUMMARY_PREFIX) or "computed by code from" not in note:
        return False
    named = [s.strip() for s in note.split(":", 1)[1].split(",")]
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
    return text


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

    @property
    def matched(self) -> bool:
        return self.difference == 0


def reconcile_statement(txs: Iterable[Tx], start: str, end: str, opening: object, closing: object, currency: str) -> StatementCheck:
    """Opening + income - expenses over [start, end] (both days included) in ONE currency, against the stated closing balance: matched, or the exact difference and the transactions it is made of.
    Computed by two routes (Decimal sums and integer minor units) that must agree. Another currency's transactions are never added in."""
    start, end = _day_or_error(start), _day_or_error(end)
    if end < start:
        raise CalcError("bad_period")
    open_, close = exact_money(opening), exact_money(closing)
    inside = sorted((t for t in txs if t.currency == currency and start <= t.day <= end), key=lambda t: (t.day, t.record_id))
    income, expenses = total(t for t in inside if t.kind == "income"), total(t for t in inside if t.kind == "expense")
    computed = (open_ + income - expenses).quantize(CENT)
    by_minor = int(open_ * 100) + sum(t.minor for t in inside if t.kind == "income") - sum(t.minor for t in inside if t.kind == "expense")
    if Decimal(by_minor) / 100 != computed:
        raise CalcError("sums_disagree")
    return StatementCheck(start, end, currency, open_, close, income, expenses, computed, (close - computed).quantize(CENT), tuple(t.record_id for t in inside))


def statement_checks(records: Iterable[Record], txs: Iterable[Tx]) -> list[StatementCheck]:
    """Every Finance statement record (a period with a stated opening and closing balance, e.g. migrated from the legacy app) reconciled against the counted transactions, oldest period first."""
    items = list(txs)
    found = []
    for r in records:
        if r.domain == MONEY_DOMAIN and r.fields.get("kind") == "statement":
            fields = r.fields
            found.append(
                reconcile_statement(
                    items, fields.get("period_start", ""), fields.get("period_end", ""), fields.get("opening", ""), fields["amount"], fields["currency"]
                )
            )
    return sorted(found, key=lambda c: (c.end, c.start, c.currency))


@dataclass(frozen=True)
class BudgetLine:
    month: str
    category: str
    currency: str
    budget: Decimal
    spent: Decimal
    variance: Decimal  # budget - spent, exact: positive is under budget, negative over

    @property
    def state(self) -> str:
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
            budgets[r.fields["currency"]][category] = exact_money(r.fields["amount"])
    items = list(txs)
    lines = []
    for currency in sorted(budgets):
        for category, (spent, budget, variance) in budget_variance(only(items, currency), month, budgets[currency]).items():
            lines.append(BudgetLine(month, category, currency, budget, spent, variance))
    return lines


@dataclass(frozen=True)
class Instalment:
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


def amortise(principal: object, annual_rate_percent: object, months: int) -> Schedule:
    """A loan amortisation schedule by code, in exact decimals: no float, the rounding stated and applied in every period, and the total interest the exact sum of the per-period interest.
    Checked by two routes: the payments add up to the principal plus the total interest, in Decimal and in integer minor units, and the balance ends at exactly zero."""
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
    with localcontext() as ctx:
        ctx.prec = 60  # far beyond any cent that is kept: only the stated roundings below ever round
        monthly = rate / 1200
        exact_payment = loan / months if monthly == 0 else loan * monthly / (1 - (1 + monthly) ** -months)
        payment = exact_payment.quantize(CENT, rounding=ROUND_HALF_UP)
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
    total_interest, total_paid = _decimal_sum(i.interest for i in rows), _decimal_sum(i.payment for i in rows)
    if total_paid != (loan + total_interest).quantize(CENT) or _minor_sum(int(i.payment * 100) for i in rows) != total_paid or balance != 0:
        raise CalcError("sums_disagree")
    return Schedule(loan, rate, payment, tuple(rows), total_interest, total_paid)
