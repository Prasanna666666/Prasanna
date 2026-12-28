"""UC-L23 (possible duplicates shown, originals kept) and FIN-02..04 (entry, edit, remove, reconcile on the normal Finance page).
Synthetic data only. Every write is one signed Core call; these tests use fake `post`/`fetch` functions and never a real Core."""

import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import pytest
from atlas_finance_web import POST_PATHS, finance_page, finance_summary, handle

from atlas_core.finance_calc import Tx, counted_total, transactions

TODAY = date(2026, 12, 23)  # pinned: the website checks a date against today, so the tests do not read the clock
ID_A = "manual-fin-0a1b2c3d-0000-4000-8000-000000000001"
ID_B = "manual-fin-0a1b2c3d-0000-4000-8000-000000000002"
ID_C = "manual-fin-0a1b2c3d-0000-4000-8000-000000000003"

SUMMARY = {
    "state": "ready",
    "currency": "EUR",
    "transaction_count": 3,
    "computed_by_code": True,
    "months": [{"month": "2026-10", "in": "1200.00", "out": "940.00"}],
    "possible_duplicates": [[ID_A, ID_B]],
}


class Core:
    """A fake signed Core: records every call and answers from a script."""

    def __init__(self, answers=None, summary=SUMMARY):
        self.calls = []
        self.answers = answers or {}
        self.summary = summary

    def post(self, path, body):
        self.calls.append((path, body))
        status = "removed" if path == "/v1/finance/entry/remove" else "saved"
        return self.answers.get(path, {"id": body.get("id", ""), "status": status})

    def fetch(self, path):
        assert path in ("/v1/finance/summary", "/v1/pages/money")
        return self.summary if path == "/v1/finance/summary" else None


def form(**fields):
    base = {"id": ID_C, "date": "2026-12-01", "amount": "12.5", "currency": "EUR", "kind": "expense", "category": "Food", "description": "Synthetic cafe"}
    return {**base, **fields}


# --- UC-L23: the duplicate warning and its identities are shown; nothing is removed ---


def test_the_page_shows_the_possible_duplicate_warning_and_both_identities():
    page = finance_page(SUMMARY).decode()
    assert "Possible duplicates" in page and ID_A in page and ID_B in page
    assert "still counted" in page  # the owner is told nothing was removed


def test_a_summary_without_duplicates_shows_no_warning():
    page = finance_page({**SUMMARY, "possible_duplicates": []}).decode()
    assert "Possible duplicates" not in page


def test_counted_total_keeps_every_look_alike_and_reports_the_group():
    same = {"day": "2026-12-01", "amount": Decimal("4.20"), "kind": "expense", "category": "Food", "merchant": "Cafe", "currency": "EUR"}
    txs = [Tx("rec-1", **same), Tx("rec-2", **same), Tx("rec-3", "2026-12-02", Decimal("9.00"), "expense", "Food", "Shop", "EUR")]
    result = counted_total(txs)
    assert result.amount == Decimal("17.40")  # both look-alikes still counted
    assert result.status == "possible_duplicates"
    assert result.duplicate_groups == (("rec-1", "rec-2"),)
    assert len(transactions([])) == 0 and len(txs) == 3  # the inputs are never reduced


def test_counted_total_is_clear_without_look_alikes():
    result = counted_total([Tx("rec-1", "2026-12-01", Decimal("1.00"), "expense", "Food", "A", "EUR")])
    assert (result.status, result.duplicate_groups) == ("clear", ())


# --- FIN-02..04 on the Finance page ---


def test_the_connected_page_offers_entry_edit_remove_and_reconcile_forms():
    page = finance_page(SUMMARY, can_write=True).decode()
    for action in ("/finance/entry", "/finance/edit", "/finance/remove", "/finance/reconcile"):
        assert f"method='post' action='{action}'" in page
    assert "name='id'" in page and "value='manual-fin-" in page  # a fresh id per form makes a re-submit idempotent


def test_without_a_core_connection_no_form_is_offered():
    assert "method='post' action=" not in finance_page(None, can_write=True).decode()
    assert "method='post' action=" not in finance_page(SUMMARY).decode()


def test_recording_an_entry_posts_one_signed_core_call_with_the_exact_amount():
    core = Core()
    status, body = handle("/finance/entry", form(), core.post, core.fetch, today=TODAY)
    assert status == 200
    assert core.calls == [
        (
            "/v1/finance/entry",
            {"id": ID_C, "date": "2026-12-01", "amount": "12.50", "currency": "EUR", "kind": "expense", "category": "Food", "description": "Synthetic cafe"},
        )
    ]
    assert b"Saved." in body


@pytest.mark.parametrize(("typed", "written"), [("7", "7.00"), ("12.5", "12.50"), ("0.25", "0.25")])
def test_an_amount_is_written_with_two_places(typed, written):
    core = Core()
    handle("/finance/entry", form(amount=typed), core.post, core.fetch, today=TODAY)
    assert core.calls[0][1]["amount"] == written


@pytest.mark.parametrize(
    "bad",
    [
        {"amount": "abc"},
        {"amount": "NaN"},
        {"amount": "-3.00"},
        {"amount": "0"},
        {"date": "2026-13-01"},
        {"kind": "transfer"},
        {"id": "not-an-id"},
        {"description": ""},
        {"currency": "euro"},
    ],
)
def test_an_invalid_entry_is_refused_and_nothing_is_sent_to_the_core(bad):
    core = Core()
    _, body = handle("/finance/entry", form(**bad), core.post, core.fetch, today=TODAY)
    assert core.calls == []
    assert b"nothing was saved" in body.lower()


def test_an_entry_dated_in_the_future_is_refused_before_the_core_sees_it():
    core = Core()
    handle("/finance/entry", form(date="2999-01-01"), core.post, core.fetch, today=TODAY)
    assert core.calls == []


def test_the_core_refusal_is_shown_and_nothing_is_claimed_saved():
    core = Core(answers={"/v1/finance/entry": None})
    _, body = handle("/finance/entry", form(), core.post, core.fetch, today=TODAY)
    assert b"Saved." not in body and b"nothing was saved" in body.lower()


def test_an_edit_saves_the_corrected_entry_then_removes_the_old_one():
    core = Core()
    _, body = handle("/finance/edit", form(replaces=ID_A), core.post, core.fetch, today=TODAY)
    assert [c[0] for c in core.calls] == ["/v1/finance/entry", "/v1/finance/entry/remove"]
    assert core.calls[1][1] == {"id": ID_A}
    assert b"Corrected." in body


def test_an_edit_never_removes_the_old_entry_when_the_corrected_one_is_not_saved():
    core = Core(answers={"/v1/finance/entry": None})
    _, body = handle("/finance/edit", form(replaces=ID_A), core.post, core.fetch, today=TODAY)
    assert [c[0] for c in core.calls] == ["/v1/finance/entry"]
    assert b"Corrected." not in body


def test_an_edit_that_names_the_same_entry_is_refused():
    core = Core()
    handle("/finance/edit", form(replaces=ID_C), core.post, core.fetch, today=TODAY)
    assert core.calls == []


def test_an_edit_reports_when_the_old_entry_could_not_be_removed():
    core = Core(answers={"/v1/finance/entry/remove": None})
    _, body = handle("/finance/edit", form(replaces=ID_A), core.post, core.fetch, today=TODAY)
    assert b"still counted" in body and b"Corrected." not in body


def test_removing_an_entry_posts_its_id_only():
    core = Core(answers={"/v1/finance/entry/remove": {"id": ID_A, "status": "removed"}})
    _, body = handle("/finance/remove", {"id": ID_A}, core.post, core.fetch, today=TODAY)
    assert core.calls == [("/v1/finance/entry/remove", {"id": ID_A})]
    assert b"Removed." in body


def test_a_remove_with_a_bad_id_is_refused_without_a_call():
    core = Core()
    handle("/finance/remove", {"id": "<script>"}, core.post, core.fetch, today=TODAY)
    assert core.calls == []


def test_reconciliation_sends_the_two_lists_and_shows_each_bucket_escaped():
    statement = {"statement": [{"id": "<b>s1</b>", "booked_on": "2026-12-01", "currency": "EUR", "amount_minor": 1250, "reference": "R1"}], "ledger": []}
    answer = {"matched": [], "only_statement": ["<b>s1</b>"], "only_ledger": [], "ambiguous": []}
    core = Core(answers={"/v1/finance/statement-reconcile": answer})
    _, body = handle("/finance/reconcile", {"lists": json.dumps(statement)}, core.post, core.fetch, today=TODAY)
    assert core.calls == [("/v1/finance/statement-reconcile", statement)]
    text = body.decode()
    assert "Only in the statement: 1" in text and "<b>s1</b>" not in text and "&lt;b&gt;s1" in text


def test_reconciliation_refuses_text_that_is_not_the_two_lists():
    core = Core()
    _, body = handle("/finance/reconcile", {"lists": "[1, 2]"}, core.post, core.fetch, today=TODAY)
    assert core.calls == [] and b"not valid" in body.lower()


def test_no_post_is_sent_without_a_core_connection():
    status, body = handle("/finance/entry", form(), None, None)
    assert status == 200 and b"Sign in to the Core" in body


def test_only_the_finance_paths_are_handled():
    assert frozenset({"/finance/entry", "/finance/edit", "/finance/remove", "/finance/reconcile", "/finance/bank-statement"}) == POST_PATHS
    core = Core()
    assert handle("/finance/other", {}, core.post, core.fetch, today=TODAY)[0] == 404
    assert core.calls == []


def test_a_valid_past_date_is_sent_unchanged():
    # The web page checks the shape only; the Core applies the future-date rule.
    core = Core()
    handle("/finance/entry", form(date=date(2026, 1, 5).isoformat()), core.post, core.fetch, today=TODAY)
    assert core.calls[0][1]["date"] == "2026-01-05"


def test_the_existing_summary_reader_is_unchanged():
    assert finance_summary(lambda path: SUMMARY) == SUMMARY
