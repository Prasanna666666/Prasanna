"""The chat can read what was spent in a month: the exact total, added up by code (FIN-01, CHAT-01)."""

from __future__ import annotations

from atlas_core.access import AllowAll
from atlas_core.finance_calc import MONEY_DOMAIN, month_figures
from atlas_core.mail import MailIndex
from atlas_core.records import InMemoryRecords, Record
from atlas_core.recordstore import WithMonthFigures


def _payment(number: int, day: str, amount: str, category: str, kind: str = "expense", currency: str = "EUR") -> Record:
    fields = {"amount": amount, "currency": currency, "kind": kind, "category": category, "merchant": f"Shop {number}"}
    return Record(f"pay-{number}", MONEY_DOMAIN, day, f"Shop {number}", fields)


ROWS = [
    _payment(1, "2026-12-03", "1250.50", "rent"),
    _payment(2, "2026-12-09", "49.75", "groceries"),
    _payment(3, "2026-11-20", "20.00", "groceries"),
    _payment(4, "2026-12-01", "3000.00", "salary", "income"),
    _payment(5, "2026-12-11", "10.00", "travel", currency="USD"),
]


def _index(tmp_path, source):
    index = MailIndex(tmp_path / "finance.db", "k" * 48, WithMonthFigures(source), MONEY_DOMAIN, access=AllowAll())
    index.scan()
    index.run(100)
    return index


def test_each_month_states_its_exact_totals_per_currency():
    pages = {key: words for key, _day, words in month_figures(ROWS)}
    assert set(pages) == {"2026-12-EUR", "2026-12-USD", "2026-11-EUR"}
    assert "you spent EUR 1,300.25 in December 2026 (2 payments)" in pages["2026-12-EUR"]
    assert "you received EUR 3,000.00" in pages["2026-12-EUR"] and "USD" not in pages["2026-12-EUR"]


def test_worked_out_totals_are_not_counted_as_records(tmp_path):
    index = _index(tmp_path, InMemoryRecords(MONEY_DOMAIN, ROWS))
    assert index.coverage()["total"] == index.coverage()["searched"] == len(ROWS)


def test_a_question_about_spending_finds_the_months_total_and_a_change_is_never_answered_from_the_old_total(tmp_path):
    source = InMemoryRecords(MONEY_DOMAIN, ROWS)
    index = _index(tmp_path, source)
    found = list(index.search(MONEY_DOMAIN, "How much did I spend this month?"))
    assert any("EUR 1,300.25" in hit["text"] for hit in found)
    source.put(_payment(6, "2026-12-12", "100.00", "groceries"))
    assert not any("EUR 1,300.25" in hit["text"] for hit in index.search(MONEY_DOMAIN, "How much did I spend this month?"))
    index.scan()
    index.run(100)
    assert any("EUR 1,400.25" in hit["text"] for hit in index.search(MONEY_DOMAIN, "How much did I spend this month?"))


def test_a_monthly_total_does_not_join_a_question_a_record_answers_better(tmp_path):
    bill = Record("bill", MONEY_DOMAIN, "2026-12-31", "Home insurance", {"amount": "28.50", "currency": "EUR", "kind": "planned_bill", "category": "home"})
    index = _index(tmp_path, InMemoryRecords(MONEY_DOMAIN, [_payment(1, "2026-12-02", "1195.00", "home"), bill]))
    index.run()
    found = list(index.search(MONEY_DOMAIN, "When does my home insurance renew?"))
    assert "Home insurance" in found[0]["text"] and not any("Total spending" in hit["text"] or hit.get("derived") for hit in found)
    assert any(hit.get("derived") for hit in index.search(MONEY_DOMAIN, "How much did I spend on home this month?"))
