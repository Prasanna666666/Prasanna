"""UC-017 and SCR-04: the Finance review workspace through the real website handler, the signed Core link and socket, over encrypted stores.
SYNTHETIC data only."""

from __future__ import annotations

import html
import re
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_finance_review_web as review_web
import pytest
from conftest import KEY
from test_domains import DomainWorld
from test_web_compare_and_filters import Website

from atlas_core.contracts import validate
from atlas_core.finance_review import Ledger, Papers, plan_change, read_paper, read_papers, scenario, workspace
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoredRecords

TODAY = "2026-12-20"


def money(rid: str, day: str, amount: str, merchant: str, kind: str = "expense", currency: str = "EUR", **extra: str) -> Record:
    return Record(
        rid, "finance", day, f"Synthetic {rid}", {"amount": amount, "currency": currency, "kind": kind, "category": "household", "merchant": merchant, **extra}
    )


LEDGER = [
    *(money(f"pay-{m}", f"2026-{m}-01", "2000.10", "Synthetic Employer", "income") for m in ("09", "10", "11")),
    *(money(f"gym-{m}", f"2026-{m}-05", "40.00", "Synthetic Gym") for m in ("09", "11")),
    money("bank-a", "2026-10-12", "42.50", "Synthetic Market"),
    money("manual-fin-b", "2026-10-12", "42.50", "Synthetic Market"),
    money("lamp", "2026-11-14", "33.33", "SYNTH LAMPS 0042 AMS"),
    money("desk", "2026-11-20", "987.65", "Synthetic Desks"),
    money("taxi", "2026-11-03", "15.00", "Synthetic Taxi", currency="GBP"),
    money("bill-1", "2026-11-28", "55.00", "Synthetic Power", "planned_bill"),
]
PAPERS = {
    "desk.txt": "RECEIPT 9\nFrom: Synthetic Desks\nTotal: EUR 987.65\nDate: 2026-11-20\n",
    "lamp.txt": "Receipt\nStore: Synthetic Lamps\nTotal paid: € 33,33\nDate: 14 November 2026\n",
    "gym.txt": "Gym contract\nProvider: Synthetic Gym\nMonthly fee: 40.00 EUR\nStart date: 2026-09-01\n",
    "vague.txt": "Receipt\nStore: Synthetic Cafe\nTotal: 12.00 EUR\nDate: 05/06/2026\n",
    "note.txt": "A synthetic note about nothing.\n" * 6 + "I lost the receipt.\n",
}


class Bench:
    def __init__(self, tmp_path: Path, *, documents: bool = True) -> None:
        self.world = DomainWorld(tmp_path)
        self.world.clock.now = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
        self.store = RecordStore(tmp_path / "finance.sqlite", KEY + "review", frozenset({"finance"}))
        for record in LEDGER:
            self.store.create(record)
        self.world.sources["finance"] = StoredRecords(self.store, "finance")
        for name, text in PAPERS.items():
            (self.world.docs / name).write_text(text, encoding="utf-8")
        self.core = self.world.build()
        self.core.start()
        self.world.enable(self.core, "finance", *(["documents"] if documents else []))
        if documents:
            self.index()
        self.link = atlas_core_link.CoreLink(self.world.client())
        self.web = Website(self.world.docs, self.link)

    def index(self) -> None:
        index = self.core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass

    def view(self, **asked) -> dict:
        view = self.link.post("/v1/finance/review", asked)
        validate("FinanceReview", view, "1.1")
        return view

    def item(self, kind: str, payee: str | None = None, where: str = "exceptions") -> dict:
        (found,) = [i for i in self.view()[where] if i["kind"] == kind and (payee is None or i.get("payee") == payee)]
        return found

    def press(self, page: str, label: str, near: str) -> str:
        """Press the one button with this label in the page's block that contains `near`, exactly as a browser would."""
        blocks = [b for b in re.split(r"(?=<li class='card'>)", page) if near in b and f">{label}</button>" in b]
        assert len(blocks) == 1, (label, near, len(blocks))
        form = next(f for f in re.findall(r"<form method='post' action='/finance/review/decide'>.*?</form>", blocks[0]) if f">{label}</button>" in f)
        fields = {k: html.unescape(v) for k, v in re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", form)}
        return self.web.call("POST", "/finance/review/decide", fields)

    def close(self) -> None:
        self.web.close()
        self.world.close()
        self.store.close()


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


def test_the_page_lists_each_exception_with_its_own_sources_and_settles_only_exact_matches(bench):
    assert "href='/finance/review'" in bench.web.call("GET", "/finance?view=records")
    page = bench.web.call("GET", "/finance/review")
    assert "Needs your decision (5)" in page
    assert "Possible repeat, 2026-10-12" in page and "Both are still counted." in page
    assert "Unusual charge, 2026-11-20" in page and "Usual amount: 40.00 EUR." in page
    assert "Read from <strong>lamp.txt</strong>" in page and "Total paid: € 33,33" in page  # the document's own line
    assert "No payment recorded for 2026-10." in page and "2026-12" not in re.findall(r"No payment recorded for ([^.]*)\.", page)[0]
    assert "vague.txt (receipt)" in page and "note.txt" not in page  # a date that reads two ways is not guessed; a passing mention is not a receipt
    assert "<textarea" not in page
    settled = bench.item("receipt", "Synthetic Desks", "settled")
    assert settled["state"] == "matched" and [r["record_id"] for r in settled["records"]] == ["desk"]
    assert bench.item("bill")["reason"] == "no_payment_recorded"
    assert "Balance not known: no statement gives one" in page  # never worked out from the records


def test_confirming_and_correcting_a_link_persists_across_a_reopened_store_and_can_be_taken_back(bench, tmp_path):
    page = bench.web.call("GET", "/finance/review")
    page = bench.press(page, "This is its payment", "SYNTH LAMPS 0042 AMS")
    assert "Saved. The payment is linked." in page and "Needs your decision (4)" in page
    linked = bench.item("receipt", "Synthetic Lamps", "settled")
    assert linked["state"] == "confirmed" and [r["record_id"] for r in linked["records"]] == ["lamp"]
    again = RecordStore(tmp_path / "finance.sqlite", KEY + "review", frozenset({"finance"}))
    assert [n[:2] for n in again.finance_ledger()[2].values()] == [("linked", "lamp")]
    again.close()
    page = bench.press(page, "Not its payment", "You confirmed this payment.")
    assert "Taken back." in page and bench.item("receipt", "Synthetic Lamps")["state"] == "open"
    page = bench.press(page, "Not its payment", "Synthetic Desks</h3><b>987.65 EUR</b></div><p>Matched by code")
    assert bench.item("receipt", "Synthetic Desks")["reason"] == "no_payment_recorded"  # code does not make the same match again
    assert {s.record.record_id: s.record for s in bench.store.in_domain("finance")} == {r.record_id: r for r in LEDGER}  # no record changed


def test_a_repeat_is_counted_once_only_when_the_owner_says_so_and_nothing_is_removed(bench):
    october = lambda: next(c for c in bench.view(**{"from": "2026-10-01", "to": "2026-10-31"})["currencies"] if c["currency"] == "EUR")["expense"]  # noqa: E731
    assert october() == "85.00"
    page = bench.press(bench.web.call("GET", "/finance/review"), "Same purchase: count once", "Possible repeat")
    assert october() == "42.50" and len(bench.store.in_domain("finance")) == len(LEDGER)
    assert bench.item("duplicate", where="settled")["records"][1]["record_id"] == "bank-a"  # the bank's own record is the original
    page = bench.press(page, "Not a repeat: count both", "Possible repeat")
    assert october() == "85.00"
    page = bench.press(page, "Separate purchases: count both", "Possible repeat")
    assert october() == "85.00" and bench.item("duplicate", where="settled")["reason"] == "kept_separate"
    page = bench.press(page, "This is expected", "Unusual charge")
    assert bench.item("unusual", where="settled")["reason"] == "expected"
    bench.store.create(money("market-c", "2026-10-12", "42.50", "Synthetic Market"))
    assert len(bench.item("duplicate")["records"]) == 3  # a new look-alike is a new question


def test_a_stale_or_foreign_decision_is_refused_and_changes_nothing(bench):
    lamp = bench.item("receipt", "Synthetic Lamps")
    body = {"id": lamp["id"], "review": lamp["review"], "decision": "link", "record_id": "lamp"}
    for bad in ({"record_id": "taxi"}, {"record_id": "missing"}, {"review": "0" * 64}, {"decision": "repeat"}, {"id": "paper-" + "0" * 32}):
        assert bench.link.post("/v1/finance/review/decide", body | bad) is None
    bench.store.create(money("lamp-2", "2026-11-15", "33.33", "Another Shop"))  # what the owner saw has changed
    assert bench.link.post("/v1/finance/review/decide", body) is None
    assert "Not saved." in bench.web.call("POST", "/finance/review/decide", body)
    assert bench.store.finance_ledger()[2] == {}


def test_a_changed_document_reopens_a_confirmed_link(bench):
    lamp = bench.item("receipt", "Synthetic Lamps")
    assert bench.link.post("/v1/finance/review/decide", {"id": lamp["id"], "review": lamp["review"], "decision": "link", "record_id": "lamp"})
    (bench.world.docs / "lamp.txt").write_text(PAPERS["lamp.txt"].replace("33,33", "35,00"), encoding="utf-8")
    bench.index()
    changed = bench.item("receipt", "Synthetic Lamps")
    assert (changed["state"], changed["reason"], changed["amount"]) == ("needs_review", "evidence_changed", "35.00")


def test_a_bill_payment_confirmed_here_is_the_one_the_rest_of_finance_sees(bench):
    page = bench.press(bench.web.call("GET", "/finance/review"), "No payment expected", "Synthetic Power")
    assert bench.item("bill", where="settled")["reason"] == "no_payment_expected"
    bench.press(page, "Look at this again", "Synthetic Power")
    assert bench.item("bill")["reason"] == "no_payment_recorded"
    bench.store.create(money("power-paid", "2026-11-28", "55.00", "Synthetic Power"))
    bill = bench.item("bill")
    assert bill["reason"] == "one_possible_payment"
    assert bench.link.post("/v1/finance/review/decide", {"id": bill["id"], "review": bill["review"], "decision": "link", "record_id": "power-paid"})
    assert bench.item("bill", where="settled")["state"] == "confirmed"
    assert bench.store.finance_for_review()[1] == {"bill-1": ("power-paid", 1)}
    assert bench.core._briefing_bills() == {"state": "ready", "bills": []}


def test_dates_and_currency_change_the_view_and_currencies_are_never_added(bench):
    page = bench.web.call("POST", "/finance/review", {"from": "2026-11-01", "to": "2026-11-30", "currency": "GBP"})
    assert (
        "GBP: net unknown" in page
        and "Money in is unknown" in page
        and "EUR: net" not in page
        and "Synthetic Taxi" in page
        and "Needs your decision (0)" in page
    )
    assert "5 more outside these dates or this currency." in page
    page = bench.web.call("POST", "/finance/review", {"from": "2026-11-01", "to": "2026-11-30"})
    assert "EUR: net 939.12 EUR" in page and "GBP: net unknown" in page
    assert "Those dates are not valid" in bench.web.call("POST", "/finance/review", {"from": "2026-12-01", "to": "2026-11-01"})


def test_editing_an_assumption_recomputes_exactly_with_its_uncertainty(bench):
    page = bench.web.call("GET", "/finance/review")
    form = {"plan_currency": "EUR", "income": "2000.10", "expense": "100.05", "one_off": "0.33", "months": "12"}
    assert "3 finished months of EUR" in page and "name='income' inputmode='decimal' maxlength='20' required value='2000.10'" in page
    plain = bench.web.call("POST", "/finance/review", form)
    assert "<td>1900.05 EUR</td><td>22800.27 EUR</td><td>not known</td><td>not known</td>" in plain  # 1900.05 x 12 - 0.33
    assert "The uncertainty is unknown" in plain and "Low case" not in plain
    full = form | {"expense": "2100.123456", "income_range": "50", "expense_range": "10.5", "starting_balance": "500.00"}
    changed = bench.web.call("POST", "/finance/review", full)
    assert "<td>Your assumptions</td><td>-100.023456 EUR</td><td>-1200.611472 EUR</td><td>-700.611472 EUR</td><td>month 5</td>" in changed
    assert "<td>Low case</td><td>-160.523456 EUR</td>" in changed and "<td>High case</td><td>-39.523456 EUR</td>" in changed
    for bad in ({"income": "about 5"}, {"income": "1e5"}, {"months": "121"}, {"months": ""}, {"expense": "-5"}):
        assert "Nothing was calculated." in bench.web.call("POST", "/finance/review", form | bad)


def test_documents_and_finance_are_each_read_only_under_their_own_permission(tmp_path):
    bench = Bench(tmp_path, documents=False)
    try:
        view = bench.view()
        assert view["papers"]["state"] == "off" and not [i for i in view["exceptions"] if "document" in i]
        assert "Atlas may not read your documents" in bench.web.call("GET", "/finance/review")
        bench.world.enable(bench.core, "documents")
        bench.index()
        assert bench.view()["papers"]["read"] == 3
        bench.core.designation.withdraw("documents", "withdraw-review-documents")
        assert bench.view()["papers"]["state"] == "off" and "lamp.txt" not in bench.web.call("GET", "/finance/review")
        bench.core.designation.withdraw("finance", "withdraw-review-finance")
        assert bench.link.post("/v1/finance/review", {}) is None
        page = bench.web.call("GET", "/finance/review")
        assert "Finance review is not available" in page and "Synthetic Market" not in page
    finally:
        bench.close()


# ---- the calculations on their own ---------------------------------------------------------------------------------------------------------------


def test_a_document_gives_a_figure_only_when_it_states_exactly_one():
    base = PAPERS["desk.txt"]
    assert read_paper("d", "v", "desk.txt", base).amount == Decimal("987.65")
    for text in (
        base + "Total: EUR 1.00\n",
        base.replace("EUR ", "$"),
        base.replace("987.65", "1,234"),
        base.replace("2026-11-20", "2026-02-30"),
        base.replace("EUR 987.65", "EUR 0.00"),
    ):
        assert read_paper("d", "v", "desk.txt", text) is None
    assert read_paper("d", "v", "x", base.replace("EUR 987.65", "1.987,65 EUR")).amount == Decimal("1987.65")
    copies = read_papers([("a", "same", "one.txt", base), ("b", "same", "copy.txt", base)], True)
    assert len(copies.found) == 1 and copies.checked == 2


def ledger(*records: Record) -> Ledger:
    return Ledger(list(records), {}, {})


def papers(*texts: str) -> Papers:
    return read_papers([(f"s{n}", f"{n:064x}", f"{n}.txt", text) for n, text in enumerate(texts)], True)


def test_one_payment_for_two_receipts_is_the_owners_choice_and_a_statement_gives_the_only_balance():
    receipt = PAPERS["desk.txt"]
    view = workspace(ledger(money("desk", "2026-11-20", "987.65", "Synthetic Desks")), papers(receipt, receipt + "Copy 2\n"), {}, "g", TODAY)
    assert [i["reason"] for i in view["exceptions"]] == ["several_possible_payments"] * 2 and not view["settled"]
    statement = money("st", "2026-11-30", "900.00", "", "statement", period_start="2026-11-01", period_end="2026-11-30", opening="2000.00")
    view = workspace(ledger(money("desk", "2026-11-20", "987.65", "Synthetic Desks"), statement), Papers(), {}, "g", TODAY)
    validate("FinanceReview", view, "1.1")
    (found,) = view["exceptions"]
    assert (found["expected"], found["difference"]) == ("1012.35", "-112.35")
    assert view["currencies"][0]["balance"] == {"state": "stated", "amount": "900.00", "as_of": "2026-11-30", "checked": "differs", "statement_id": "st"}
    early = workspace(ledger(statement), Papers(), {"to": "2026-11-29"}, "g", TODAY)
    assert early["currencies"][0]["balance"] == {"state": "unknown"}  # a later balance is not claimed for an earlier day


def test_a_receipt_dated_another_day_is_a_candidate_for_review_and_never_an_exact_match():
    receipt = PAPERS["desk.txt"]
    dated = receipt.replace("2026-11-20", "2026-11-25")
    view = workspace(ledger(money("desk", "2026-11-20", "987.65", "Synthetic Desks")), papers(dated), {}, "g", TODAY)
    (found,) = view["exceptions"]
    assert found["reason"] == "no_payment_recorded"  # not "matched_exactly": the dates differ
    assert found["candidates"] and found["candidates"][0]["record_id"] == "desk"  # offered for the owner to review


def test_a_receipt_with_two_same_day_same_amount_expenses_is_ambiguous_open_and_neither_is_matched():
    receipt = PAPERS["desk.txt"]
    twice = ledger(money("desk", "2026-11-20", "987.65", "Synthetic Desks"), money("desk-2", "2026-11-20", "987.65", "Synthetic Desks"))
    view = workspace(twice, papers(receipt), {}, "g", TODAY)
    validate("FinanceReview", view, "1.1")
    (found,) = [i for i in view["exceptions"] if i["kind"] == "receipt"]  # the expenses also raise a separate "looks_repeated" item
    assert found["state"] == "open" and found["reason"] == "several_possible_payments"  # never "matched_exactly" on a guess
    assert not found.get("records")  # no record is attached until the owner confirms one
    assert {c["record_id"] for c in found["candidates"]} == {"desk", "desk-2"} and "link" in found["actions"]


def test_only_whole_finished_months_give_a_starting_figure():
    rows = [money(f"m{n}", f"2026-{n}-10", f"{n}.00", "Shop") for n in ("09", "10", "11", "12")]
    base = lambda **dates: workspace(ledger(*rows), Papers(), dates, "g", TODAY)["baselines"][0]  # noqa: E731
    assert (base()["months"], base()["expense"], base()["expense_spread"]) == (3, "10.00", "1.00")
    assert base(**{"from": "2026-09-02"})["months"] == 2 and base(**{"from": "2026-10-01", "to": "2026-11-29"})["months"] == 1


def test_a_month_with_no_income_records_is_left_out_of_the_money_in_baseline_and_is_not_counted_as_zero():
    rows = [
        money("s-in", "2026-09-10", "100.00", "Shop", "income"),
        money("s-out", "2026-09-11", "10.00", "Shop"),
        money("o-out", "2026-10-11", "20.00", "Shop"),  # October has money out and no money in
        money("n-in", "2026-11-10", "120.00", "Shop", "income"),
        money("n-out", "2026-11-11", "30.00", "Shop"),
    ]
    base = workspace(ledger(*rows), Papers(), {}, "g", TODAY)["baselines"][0]
    assert base["months"] == 3
    assert (base["income"], base["income_month"], base["income_spread"]) == ("100.00", "2026-09", "20.00")  # two real months, not 0 in October
    assert (base["expense"], base["expense_month"], base["expense_spread"]) == ("20.00", "2026-10", "10.00")  # every month has money out


def test_a_kind_with_no_records_is_unknown_in_the_totals_and_the_net_and_has_no_baseline_figure():
    rows = [money("e1", "2026-10-05", "12.00", "Shop"), money("e2", "2026-11-05", "8.00", "Shop")]
    view = workspace(ledger(*rows), Papers(), {}, "g", TODAY)
    cur = view["currencies"][0]
    assert (cur["income"], cur["expense"], cur["net"]) == ("unknown", "20.00", "unknown")
    base = view["baselines"][0]
    assert "income" not in base and "income_month" not in base and base["expense"] == "8.00"
    plan = scenario({"currency": "EUR", "income": "10", "expense": "5", "months": 1}, base)
    assert "recorded_change" not in plan  # no recorded money in to compare with: not compared against zero
    page = review_web.page(view, {})
    assert b"Money in is unknown" in page and b"net unknown" in page and b"<b>0.00 EUR</b>" not in page


def test_records_that_contradict_each_other_give_no_figure():
    broken = money("two", "2026-11-20", "2.00", "Shop", duplicate_of="one")
    assert workspace(ledger(money("one", "2026-11-20", "1.00", "Shop"), broken), Papers(), {}, "g", TODAY) == {"state": "failed", "code": "bad_duplicate"}


def test_a_scenario_never_lets_an_amount_fall_below_zero_and_the_page_escapes_what_it_shows():
    plan = scenario({"currency": "EUR", "income": "10", "expense": "5", "income_range": "50", "expense_range": "50", "months": 2}, {})
    assert [c["net_per_month"] for c in plan["cases"]] == ["-55.00", "5.00", "60.00"] and "difference" not in plan
    view = workspace(ledger(money("x", "2026-11-28", "9.00", "<script>x</script>", "planned_bill")), Papers(), {}, "g", TODAY)
    assert b"<script>x" not in review_web.page(view, {})
    assert b"not available" in review_web.handle("/finance/review", {}, None, date(2026, 12, 20))


INVOICE = "Invoice 7\nFrom: Synthetic Supplies\nAmount due: EUR 120.00\nDue date: 2026-11-20\n"


def test_an_invoice_due_date_is_not_taken_for_the_payment_date():
    view = workspace(ledger(money("pay", "2026-11-20", "120.00", "Synthetic Supplies")), papers(INVOICE), {}, "g", TODAY)
    (found,) = view["exceptions"]
    assert found["kind"] == "invoice" and found["reason"] == "no_payment_recorded" and found["records"] == []
    assert found["date_kind"] == "due_date" and found["date"] == "2026-11-20" and "paid_on" not in found
    assert found["candidates"][0]["record_id"] == "pay" and found["candidates"][0]["why"] == ["same_payee", "same_amount"]  # offered, not matched


def test_an_invoice_stating_its_own_payment_date_matches_on_that_date_only():
    paid = INVOICE.replace("Due date: 2026-11-20", "Due date: 2026-11-30") + "Paid on: 2026-11-20\n"
    view = workspace(ledger(money("pay", "2026-11-20", "120.00", "Synthetic Supplies")), papers(paid), {}, "g", TODAY)
    (found,) = view["exceptions"] if view["exceptions"] else view["settled"]
    assert found["reason"] == "matched_exactly" and found["date_kind"] == "due_date" and found["paid_on"] == "2026-11-20"
    assert [r["record_id"] for r in found["records"]] == ["pay"]
    late = workspace(ledger(money("pay", "2026-11-30", "120.00", "Synthetic Supplies")), papers(paid), {}, "g", TODAY)
    assert late["exceptions"][0]["reason"] == "no_payment_recorded"  # the payment on the due date is not the stated payment date


def test_two_contracts_that_overlap_claim_the_same_payments_explicitly_and_neither_is_matched():
    first = "Gym contract\nProvider: Synthetic Gym\nMonthly fee: 40.00 EUR\nStart date: 2026-09-01\n"
    second = first.replace("2026-09-01", "2026-10-01")
    records = [money("oct", "2026-10-05", "40.00", "Synthetic Gym"), money("nov", "2026-11-05", "40.00", "Synthetic Gym")]
    view = workspace(ledger(*records), papers(first, second), {}, "g", TODAY)
    assert len(view["exceptions"]) == 2
    for found in view["exceptions"]:
        assert found["reason"] == "overlapping_contracts" and found["state"] == "open" and found["records"] == []
        assert sorted(r["record_id"] for r in found["overlaps"]) == ["nov", "oct"]
        assert sorted(c["record_id"] for c in found["candidates"]) == ["nov", "oct"]  # the owner can link either payment, or settle one contract
        assert all(len(r["claimed_by"]) == 2 for r in found["overlaps"])
    assert {d["name"] for d in view["exceptions"][0]["overlaps"][0]["claimed_by"]} == {"0.txt", "1.txt"}


def test_settling_one_of_two_overlapping_contracts_frees_their_shared_payment_for_the_other_and_link_and_undo_work():
    first = "Gym contract\nProvider: Synthetic Gym\nMonthly fee: 40.00 EUR\nStart date: 2026-09-01\n"
    second = first.replace("2026-09-01", "2026-10-01")
    records = [money("oct", "2026-10-05", "40.00", "Synthetic Gym")]
    docs = papers(first, second)
    notes: dict[str, tuple[str, str | None, str, int]] = {}

    def look() -> dict[str, dict]:
        view = workspace(Ledger(records, {}, notes), docs, {}, "g", TODAY)
        return {i["document"]["name"]: i for i in view["exceptions"] + view["settled"]}

    def act(name: str, decision: str, record_id: str | None = None) -> None:
        found = look()[name]
        asked = {"id": found["id"], "review": found["review"], "decision": decision} | ({"record_id": record_id} if record_id else {})
        change = plan_change(Ledger(records, {}, notes), docs, asked, "g", TODAY)
        if change.decision is None:
            notes.pop(change.target, None)
        else:
            notes[change.target] = (change.decision, change.record_id, change.evidence, 1)

    assert {n: (i["state"], i["reason"]) for n, i in look().items()} == {
        "0.txt": ("open", "overlapping_contracts"),
        "1.txt": ("open", "overlapping_contracts"),
    }
    act("0.txt", "settle")
    assert look()["0.txt"]["state"] == "settled"
    other = look()["1.txt"]  # the payment is no longer claimed by the settled contract, so the other one is matched and can be linked
    assert (other["state"], other["reason"]) == ("matched", "matched_exactly") and [r["record_id"] for r in other["records"]] == ["oct"]
    assert "link" in other["actions"] and [c["record_id"] for c in other["candidates"]] == ["oct"]
    act("1.txt", "link", "oct")
    linked = look()["1.txt"]
    assert (linked["state"], linked["reason"]) == ("confirmed", "confirmed_by_owner") and look()["0.txt"]["state"] == "settled"
    act("1.txt", "reopen")  # undo the link
    undone = look()["1.txt"]
    assert undone["state"] == "open" and undone["records"] == [] and [c["record_id"] for c in undone["candidates"]] == ["oct"]
    act("0.txt", "reopen")  # undo the settle: the first contract claims the payment again, by code
    assert look()["0.txt"]["state"] == "matched" and look()["1.txt"]["reason"] == "no_payment_recorded"
    assert "overlapping_contracts" not in {i["reason"] for i in look().values()}


def test_a_document_figure_gives_its_line_and_the_excerpt_is_said_to_be_normalized():
    text = "Receipt\nStore:   Synthetic   Lamps\n\nTotal paid: \u20ac 33,33\nDate: 14 November 2026\n"
    assert read_paper("d", "v", "lamp.txt", text).lines == (2, 4, 5)
    (found,) = workspace(ledger(), papers(text), {}, "g", TODAY)["exceptions"]
    assert found["document"]["lines"] == [2, 4, 5] and found["document"]["excerpt_normalized"] is True
    assert found["document"]["excerpt_truncated"] is False
    assert found["document"]["quotes"] == ["Store: Synthetic Lamps", "Total paid: \u20ac 33,33", "Date: 14 November 2026"]


def test_a_document_excerpt_longer_than_the_page_shows_is_said_to_be_cut():
    long = "Receipt\nStore: " + "Synthetic " * 30 + "\nTotal: EUR 9.00\nDate: 2026-11-20\n"
    (found,) = workspace(ledger(), papers(long), {}, "g", TODAY)["exceptions"]
    assert found["document"]["excerpt_truncated"] is True and found["document"]["lines"] == [2, 3, 4]
    assert all(len(quote) <= 200 for quote in found["document"]["quotes"])


def test_the_page_names_the_overlapping_contracts_the_document_line_and_says_the_excerpt_is_normalised():
    first = "Gym contract\nProvider:   Synthetic   Gym\nMonthly fee: 40.00 EUR\nStart date: 2026-09-01\n"
    second = first.replace("2026-09-01", "2026-10-01")
    records = [money("oct", "2026-10-05", "40.00", "Synthetic Gym"), money("nov", "2026-11-05", "40.00", "Synthetic Gym")]
    page = review_web.page(workspace(ledger(*records), papers(first, second), {}, "g", TODAY), {}).decode("utf-8")
    assert "Covered by more than one contract" in page and "in 0.txt, 1.txt" in page
    assert "line 2: Provider: Synthetic Gym" in page and "whitespace-normalised, not as the file" in page
    assert "Two contracts cover this payment" in page


def test_changed_settlement_reclaims_overlapping_payment_until_new_review():
    from atlas_core.evidence import sha256_text

    first = "Gym contract\nProvider: Synthetic Gym\nMonthly fee: 40.00 EUR\nStart date: 2026-09-01\n"
    second = first.replace("2026-09-01", "2026-10-01")
    records = [money("oct", "2026-10-05", "40.00", "Synthetic Gym")]
    before = read_papers([("first", sha256_text(first), "first.txt", first), ("second", sha256_text(second), "second.txt", second)], True)
    view = workspace(Ledger(records, {}, {}), before, {}, "g", TODAY)
    chosen = next(i for i in view["exceptions"] if i["document"]["source_id"] == "first")
    change = plan_change(Ledger(records, {}, {}), before, {"id": chosen["id"], "review": chosen["review"], "decision": "settle"}, "g", TODAY)
    notes = {change.target: (change.decision, change.record_id, change.evidence, 1)}
    settled = workspace(Ledger(records, {}, notes), before, {}, "g", TODAY)
    assert any(i["state"] == "matched" and i["document"]["source_id"] == "second" for i in settled["settled"])
    revised = first + "Owner-added note\n"
    after = read_papers([("first", sha256_text(revised), "first.txt", revised), ("second", sha256_text(second), "second.txt", second)], True)
    reopened = workspace(Ledger(records, {}, notes), after, {}, "g", TODAY)
    states = {i["document"]["source_id"]: i for i in reopened["exceptions"]}
    assert states["first"]["reason"] == "evidence_changed" and states["first"]["records"] == []
    assert states["second"]["reason"] == "overlapping_contracts" and states["second"]["records"] == []
    assert all(i["overlaps"][0]["record_id"] == "oct" for i in states.values())
    assert not reopened["settled"]


def test_selected_original_and_stale_contract_settlement_across_real_finance_routes(bench):
    """Two distinct same-name original files, exact whitespace/locator, owner settlement and changed-source refusal."""
    from atlas_core.documents import source_id_for

    first = PAPERS["gym.txt"].replace("Provider: Synthetic Gym", "Provider:   Synthetic   Gym")
    root = bench.world.docs
    (root / "gym.txt").write_text(first, encoding="utf-8")
    (root / "other").mkdir()
    second = first.replace("2026-09-01", "2026-10-01")
    (root / "other" / "gym.txt").write_text(second, encoding="utf-8")
    bench.index()
    root_id, other_id = source_id_for("gym.txt"), source_id_for("other/gym.txt")

    def contracts():
        view = bench.view()
        return {i["document"]["source_id"]: i for i in view["exceptions"] + view["settled"] if i["kind"] == "contract"}

    before = contracts()
    first_item, second_item = before[root_id], before[other_id]
    assert first_item["reason"] == second_item["reason"] == "overlapping_contracts"
    page = bench.web.call("GET", "/finance/review")
    forms = re.findall(r"<form method='post' action='/finance/review/source'>.*?</form>", page)
    selection = {
        values["source_id"]: values
        for form in forms
        if (values := {k: html.unescape(v) for k, v in re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", form)})
    }
    assert {root_id, other_id} <= set(selection)
    for ident, path in ((root_id, "gym.txt"), (other_id, "other/gym.txt")):
        opened = bench.link.post(review_web.CORE_SOURCE, selection[ident])
        validate("FinancePaperSource", opened, "1.1")
        assert opened["path"] == path and opened["version"] == before[ident]["document"]["version"]
        assert any(line["text"] == "Provider:   Synthetic   Gym" for line in opened["lines"])
        shown = bench.web.call("POST", review_web.SOURCE, selection[ident])
        assert path in shown and "Provider:   Synthetic   Gym" in shown and opened["version"] in shown

    settle = {"id": first_item["id"], "review": first_item["review"], "decision": "settle"}
    bench.web.call("POST", "/finance/review/decide", settle)
    current = contracts()
    assert current[root_id]["state"] == "settled" and not current[other_id].get("overlaps")
    assert any(r["record_id"] == "gym-11" for r in current[other_id]["records"])
    # Change the settled paper's original bytes and reindex; its previous settlement must no longer release the shared payment.
    (root / "gym.txt").write_text(first + "Reviewed new terms.\n", encoding="utf-8")
    bench.index()
    new = contracts()
    assert new[root_id]["reason"] == "evidence_changed"
    assert new[other_id]["reason"] == "overlapping_contracts" and not new[other_id]["records"]
    assert bench.link.post(review_web.CORE_SOURCE, selection[root_id]) is None
    gone = bench.web.call("POST", review_web.SOURCE, selection[root_id])
    assert "Original evidence unavailable" in gone and "Provider:" not in gone
    refreshed = bench.link.post(review_web.CORE_SOURCE, {"source_id": root_id, "version": new[root_id]["document"]["version"]})
    assert refreshed["version"] != selection[root_id]["version"]
    bench.core.designation.withdraw("documents", "finance-source-test")
    assert bench.link.post(review_web.CORE_SOURCE, selection[other_id]) is None
    denied = bench.web.call("POST", review_web.SOURCE, selection[other_id])
    assert "Original evidence unavailable" in denied and "Provider:" not in denied


def test_changed_receipt_settlement_does_not_release_same_day_payment_to_another_receipt():
    from atlas_core.evidence import sha256_text

    first = PAPERS["desk.txt"]
    second = first + "Second receipt\n"
    records = [money("desk", "2026-11-20", "987.65", "Synthetic Desks")]
    before = read_papers([("first", sha256_text(first), "first.txt", first), ("second", sha256_text(second), "second.txt", second)], True)
    view = workspace(Ledger(records, {}, {}), before, {}, "g", TODAY)
    chosen = next(i for i in view["exceptions"] if i["document"]["source_id"] == "first")
    change = plan_change(Ledger(records, {}, {}), before, {"id": chosen["id"], "review": chosen["review"], "decision": "settle"}, "g", TODAY)
    notes = {change.target: (change.decision, change.record_id, change.evidence, 1)}
    assert len(workspace(Ledger(records, {}, notes), before, {}, "g", TODAY)["settled"]) == 2
    revised = first + "Changed receipt note\n"
    after = read_papers([("first", sha256_text(revised), "first.txt", revised), ("second", sha256_text(second), "second.txt", second)], True)
    reopened = workspace(Ledger(records, {}, notes), after, {}, "g", TODAY)
    assert not reopened["settled"]
    states = {i["document"]["source_id"]: i for i in reopened["exceptions"]}
    assert states["first"]["reason"] == "evidence_changed" and states["second"]["reason"] == "several_possible_payments"


def test_a_signed_finance_review_ends_at_the_owner_disconnect_and_reads_no_finance_record_afterwards(bench, monkeypatch):
    """PRD-O02 (25 Dec 2026 signed synthetic fixture): the owner reviews Finance through the signed Core link, then disconnects Finance. The
    disconnect ends access at once: the signed review returns nothing, the page shows no record or amount, and the review does not read the
    Finance store again (no `finance_ledger` call after the disconnect)."""
    reads: list[str] = []
    real_ledger = StoredRecords.finance_ledger

    def counted_ledger(self):
        reads.append(self.domain)
        return real_ledger(self)

    monkeypatch.setattr(StoredRecords, "finance_ledger", counted_ledger)
    assert "Synthetic Market" in bench.web.call("GET", "/finance/review")  # reviewed while connected
    assert bench.link.post("/v1/finance/review", {}) is not None
    assert reads  # the review read the Finance store while enabled
    grant = next(g["grant_id"] for g in bench.link.fetch("/v1/consent")["grants"] if g["source_type"] == "finance")

    bench.core.designation.withdraw("finance", "disconnect-review-finance-fixture")
    reads.clear()

    assert bench.link.post("/v1/finance/review", {}) is None  # the signed review no longer answers
    page = bench.web.call("GET", "/finance/review")
    assert "Finance review is not available" in page and "Synthetic Market" not in page and "Synthetic Desks" not in page
    assert "987.65" not in page and grant not in page
    assert reads == []  # the Finance store is not read after the disconnect


def test_the_finance_store_is_encrypted_at_rest_and_a_wrong_key_is_refused(tmp_path):
    """PRD-O02 (docs/genesis/DECISIONS.md, 26 Dec 2026): the Finance record store is an app-level encrypted store named in ADR-HYBRID-ISOLATION.md.
    The file on disk holds no readable record text, and only the right key opens it. SYNTHETIC data only."""
    from kit.db import EncryptionError

    path = tmp_path / "finance-at-rest.sqlite"
    store = RecordStore(path, KEY + "review", frozenset({"finance"}))
    store.create(money("rest-1", "2026-11-02", "77.70", "Synthetic Atrest Merchant"))
    store.close()
    raw = path.read_bytes()
    assert b"Synthetic Atrest Merchant" not in raw and b"77.70" not in raw and b"SQLite format 3" not in raw
    with pytest.raises(EncryptionError):
        RecordStore(path, KEY + "wrong", frozenset({"finance"}))
    again = RecordStore(path, KEY + "review", frozenset({"finance"}))
    assert [s.record.record_id for s in again.in_domain("finance")] == ["rest-1"]
    again.close()


def test_the_finance_page_shows_the_prepared_exceptions_without_an_entry_form_open(bench):
    page = bench.web.call("GET", "/finance?view=records")
    view = bench.view()
    assert f"Prepared for you to check ({view['exception_count']})" in page
    panel = re.search(r"<section id='exceptions'>.*?</section>", page, re.S).group(0)
    assert "Synthetic Desks" in panel or "Synthetic Market" in panel
    assert "Open the sources and decide" in panel and "<form" not in panel
    assert "<details open" not in page and "Record an entry" in page.split("<summary>Add, correct or import records</summary>")[1]
    ahead = view["exception_count"]
    bench.press(bench.web.call("GET", "/finance/review"), "Same purchase: count once", "Possible repeat")
    assert f"Prepared for you to check ({ahead - 1})" in bench.web.call("GET", "/finance?view=records")


def test_the_core_has_built_the_1_1_contract_before_it_says_it_is_ready(monkeypatch, capsys):
    import argparse
    import io
    import threading

    from atlas_core import serve

    order: list[str] = []

    class Quiet:
        def start(self) -> None:
            order.append("start")

        def close(self) -> bool:
            return True

    done = threading.Event()
    done.set()
    monkeypatch.setattr(serve, "type_names", lambda version: order.append(f"contract {version}"))
    monkeypatch.setattr(serve, "_open_core", lambda *_: Quiet())
    monkeypatch.setattr(serve, "_options", lambda _args: None)
    monkeypatch.setattr(serve, "_stop_on_signal_or_orphaning", lambda: done)
    monkeypatch.setattr(serve, "read_code", lambda _stream: "synthetic")
    monkeypatch.setattr(serve.sys, "stdin", io.StringIO())
    args = argparse.Namespace(relay_bind=None, socket="unused", data_dir="unused", relay_tls_certificate=None, relay_tls_key=None)
    assert serve._run_server(args) == 0
    assert order == ["contract 1.1", "start"] and "READY" in capsys.readouterr().out
