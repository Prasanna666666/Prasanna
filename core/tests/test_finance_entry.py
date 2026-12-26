"""Owner-entered Finance rows are exact, local, encrypted and bound to consent at commit."""

import json
from datetime import date

import pytest
from conftest import KEY
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.errors import CoreError
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

PATH = "/v1/finance/entry"
ENTRY = {
    "id": "manual-fin-23456789-ABCD-EF01-2345-678901234567",
    "date": "2026-10-12",
    "amount": "500.25",
    "kind": "expense",
    "currency": "INR",
    "description": "PRIVATE_LABEL_475",
    "category": "groceries",
}


@pytest.fixture
def finance(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register("phone-device-0001", world.key.public_key(), owner=False)
    path, key = tmp_path / "finance.sqlite", KEY + "manual-finance"
    store = RecordStore(path, key, frozenset({"finance"}))
    records = StoredRecords(store, "finance")
    world.sources["finance"] = records
    core = world.build()
    try:
        yield world, core, records, path, key
    finally:
        world.close()
        store.close()


def send(world, core, path, body=None, *, client="client-mac-0001"):
    data = b"" if body is None else json.dumps(body).encode()
    verb = "GET" if body is None else "POST"
    headers = sign_request(world.key, client, verb, path, data, world.clock(), version="1.1")
    reply = core.api.handle(Request(verb, path, headers, data))
    return reply.status, json.loads(reply.body)


def test_manual_expense_updates_local_inr_balance_and_removal_cannot_replay(finance):
    world, core, source, path, key = finance
    assert send(world, core, PATH, ENTRY)[0] == 403
    world.enable(core, "finance")
    assert send(world, core, PATH, ENTRY, client="phone-device-0001")[0] == 403
    assert send(world, core, PATH, {**ENTRY, "amount": "1.0000001"})[0] == 400
    assert send(world, core, PATH, {**ENTRY, "amount": "0.00"})[0] == 400
    assert send(world, core, PATH, {**ENTRY, "date": "2099-12-01"})[0] == 400
    assert send(world, core, PATH, ENTRY) == (200, {"id": ENTRY["id"], "status": "saved"})
    assert send(world, core, PATH, ENTRY)[1]["status"] == "already_saved"
    assert send(world, core, PATH, {**ENTRY, "amount": "600.00"})[0] == 409
    _, loaded = send(world, core, "/v1/finance/summary")
    assert (loaded["currency"], loaded["latest"]["total"], loaded["transaction_count"]) == ("INR", "500.25", 1)
    reopened = RecordStore(path, key, frozenset({"finance"}))
    try:
        assert StoredRecords(reopened, "finance").records == source.records
    finally:
        reopened.close()
    assert ENTRY["description"].encode() not in path.read_bytes()
    assert send(world, core, PATH + "/remove", {"id": ENTRY["id"]})[1]["status"] == "removed"
    assert send(world, core, PATH + "/remove", {"id": ENTRY["id"]})[1]["status"] == "already_removed"
    assert send(world, core, "/v1/finance/summary")[1]["state"] == "empty"
    assert send(world, core, PATH, ENTRY)[0] == 409


def test_finance_entry_rolls_back_if_permission_changes_after_staging(finance, monkeypatch):
    world, core, source, _, _ = finance
    world.enable(core, "finance")
    original = core.designation.commit_if_current

    def revoke_then_check(domain, grant, commit):
        core.designation.withdraw("finance", "withdraw-before-bookkeeping-commit")
        return original(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", revoke_then_check)
    assert send(world, core, PATH, ENTRY)[0] == 403 and source.records == {}
    assert source._store.latest_seq() == 0


def test_income_only_is_visible_as_local_cash_flow_not_an_account_balance(finance):
    world, core, _, _, _ = finance
    world.enable(core, "finance")
    local = {**ENTRY, "kind": "income", "amount": "500.25"}
    assert send(world, core, PATH, local)[0] == 200
    status, summary = send(world, core, "/v1/finance/summary")
    assert status == 200 and summary["state"] == "empty" and summary["latest"] is None
    assert summary["cash_flow"] == [
        {"currency": "INR", "month": "2026-10", "income": "500.25", "expense": "0.00", "net": "500.25", "record_ids": [ENTRY["id"]]}
    ]
    euro = {**ENTRY, "id": "manual-fin-23456789-ABCD-EF01-2345-678901234569", "amount": "30.00", "currency": "EUR"}
    assert send(world, core, PATH, euro)[0] == 200
    assert send(world, core, "/v1/finance/summary")[1]["cash_flow"] == [
        {"currency": "EUR", "month": "2026-10", "income": "0.00", "expense": "30.00", "net": "-30.00", "record_ids": [euro["id"]]},
        *summary["cash_flow"],
    ]


def test_planned_bill_is_encrypted_repeat_safe_and_never_counted_as_a_transaction(finance):
    world, core, source, path, key = finance
    bill = {**ENTRY, "kind": "planned_bill", "date": "2027-01-12"}
    assert send(world, core, PATH, bill)[0] == 403
    world.enable(core, "finance")
    assert send(world, core, PATH, bill, client="phone-device-0001")[0] == 403
    assert send(world, core, PATH, {**bill, "date": "2027-02-30"})[0] == 400
    assert send(world, core, PATH, bill)[1]["status"] == "saved"
    assert send(world, core, PATH, bill)[1]["status"] == "already_saved"
    _, view = send(world, core, "/v1/finance/summary")
    assert view["state"] == "empty" and view["transaction_count"] == 0
    assert "cash_flow" not in view and view["latest"] is None
    assert view["planned_bills"] == [
        {"description": bill["description"], "due_date": bill["date"], "amount": bill["amount"], "currency": bill["currency"], "plan_id": bill["id"]},
    ]
    assert bill["description"].encode() not in path.read_bytes()
    reopened = RecordStore(path, key, frozenset({"finance"}))
    try:
        assert StoredRecords(reopened, "finance").records == source.records
    finally:
        reopened.close()
    assert send(world, core, PATH + "/remove", {"id": bill["id"]})[1]["status"] == "removed"
    assert "planned_bills" not in send(world, core, "/v1/finance/summary")[1]


def test_bill_candidate_is_exact_unique_read_only_and_withdrawal_hides_it(finance):
    world, core, source, _, _ = finance
    world.enable(core, "finance")
    bill = {**ENTRY, "id": "manual-fin-33456789-abcd-ef01-2345-678901234567", "kind": "planned_bill"}
    different_day = {**ENTRY, "id": "manual-fin-43456789-abcd-ef01-2345-678901234567", "date": "2026-10-11"}
    different_currency = {**ENTRY, "id": "manual-fin-53456789-abcd-ef01-2345-678901234567", "currency": "EUR"}
    for row in (bill, different_day, different_currency):
        assert send(world, core, PATH, row)[0] == 200
    view = send(world, core, "/v1/finance/summary")[1]
    assert "expense_match" not in view["planned_bills"][0]
    assert send(world, core, PATH, {**ENTRY, "description": ENTRY["description"].lower()})[0] == 200
    view = send(world, core, "/v1/finance/summary")[1]
    assert view["transaction_count"] == 3
    assert view["planned_bills"][0]["expense_match"] == "unique"
    assert view["planned_bills"][0]["matching_expense_id"] == ENTRY["id"]
    assert view["planned_bills"][0]["matching_expense_merchant"] == ENTRY["description"].lower()
    assert view["planned_bills"][0]["matching_expense_category"] == ENTRY["category"]
    assert len(source.records) == 4
    another_plan = {**bill, "id": "manual-fin-63456789-abcd-ef01-2345-678901234567"}
    assert send(world, core, PATH, another_plan)[0] == 200
    view = send(world, core, "/v1/finance/summary")[1]
    assert len(view["planned_bills"]) == 2 and view["transaction_count"] == 3
    assert all(row["expense_match"] == "ambiguous" and "matching_expense_id" not in row for row in view["planned_bills"])
    assert all(not any(key.startswith("matching_expense_") for key in row) for row in view["planned_bills"])
    core.designation.withdraw("finance", "withdraw-fixture-finance")
    view = send(world, core, "/v1/finance/summary")[1]
    assert view["state"] == "denied" and "planned_bills" not in view


def test_month_evidence_matches_exact_totals_and_cannot_mix_pages_or_grants(finance, monkeypatch):
    from atlas_core import finance_calc

    monkeypatch.setattr(finance_calc, "EVIDENCE_PAGE_SIZE", 2)
    world, core, source, _, _ = finance
    route = "/v1/finance/month-evidence"
    query = {"month": "2026-10", "currency": "INR"}
    assert send(world, core, route, query) == (200, {"state": "denied"})
    world.enable(core, "finance")
    assert send(world, core, route, query, client="phone-device-0001")[0] == 403
    assert send(world, core, route, {**query, "month": "2026-13"})[0] == 400
    assert send(world, core, route, {**query, "cursor": "-1:bogus"})[0] == 400
    assert send(world, core, route, query)[1]["rows"] == []

    def row(number, **settings):
        return {**ENTRY, "id": f"manual-fin-23456789-ABCD-EF01-2345-{number:012d}", **settings}

    originals = [
        row(1, kind="income", amount="80.25"),
        row(2, amount="10.01"),
        row(3, amount="20.02"),
        row(4, amount="52.50", currency="EUR"),
        row(5, amount="13.00", date="2026-09-10"),
        row(6, kind="planned_bill", amount="5.00"),
    ]
    for item in originals:
        assert send(world, core, PATH, item)[0] == 200
    status, page = send(world, core, route, query)
    assert status == 200 and page["state"] == "ready" and page["count"] == 3
    assert (page["income"], page["expense"], page["net"]) == ("80.25", "30.03", "50.22")
    assert [entry["record_id"] for entry in page["rows"]] == [originals[2]["id"], originals[1]["id"]]
    result = send(world, core, route, {**query, "cursor": page["next"]})[1]
    assert [entry["record_id"] for entry in result["rows"]] == [originals[0]["id"]]
    assert result["rows"][0]["kind"] == "income" and result["next"] is None
    assert send(world, core, route, {**query, "cursor": result["previous"]})[1] == page

    source._store.update(originals[0]["id"], 1, title="Changed", fields={"merchant": "Changed merchant"})
    assert send(world, core, route, {**query, "cursor": page["next"]}) == (200, {"state": "changed"})
    page = send(world, core, route, query)[1]
    core.designation.withdraw("finance", "withdraw-month-evidence-before-next")
    assert send(world, core, route, {**query, "cursor": page["next"]}) == (200, {"state": "denied"})
    world.enable(core, "finance")
    assert send(world, core, route, {**query, "cursor": page["next"]}) == (200, {"state": "changed"})


def test_month_evidence_withdrawal_during_aggregation_withholds_every_source(finance, monkeypatch):
    from atlas_core import service

    world, core, _, _, _ = finance
    world.enable(core, "finance")
    assert send(world, core, PATH, ENTRY)[0] == 200
    original = service.monthly_evidence

    def aggregate_then_withdraw(*args):
        data = original(*args)
        core.designation.withdraw("finance", "withdraw-month-evidence-during-read")
        return data

    monkeypatch.setattr(service, "monthly_evidence", aggregate_then_withdraw)
    assert send(world, core, "/v1/finance/month-evidence", {"month": "2026-10", "currency": "INR"}) == (200, {"state": "denied"})


def test_statement_remains_visible_without_expenses_and_does_not_assert_empty_reconciliation(finance):
    from atlas_core.records import Record

    world, core, source, _, _ = finance
    statement = Record(
        "local-statement-oct",
        "finance",
        "2026-10-31",
        "Snapshot balance",
        {
            "amount": "500.25",
            "opening": "500.25",
            "currency": "INR",
            "kind": "statement",
            "period_start": "2026-10-01",
            "period_end": "2026-10-31",
        },
    )
    source._store.create(statement)
    assert "statements" not in send(world, core, "/v1/finance/summary")[1]
    world.enable(core, "finance")
    summary = send(world, core, "/v1/finance/summary")[1]
    assert summary["state"] == "empty" and summary["transaction_count"] == 0
    check = summary["statements"][0]
    assert (check["statement_id"], check["state"], check["closing"], check["transaction_ids"]) == (statement.record_id, "recorded_only", "500.25", [])
    assert send(world, core, PATH, {**ENTRY, "kind": "income", "amount": "1.25"})[0] == 200
    updated = send(world, core, "/v1/finance/summary")[1]
    assert updated["state"] == "empty" and updated["transaction_count"] == 1
    check = updated["statements"][0]
    assert (check["state"], check["computed_closing"], check["transaction_ids"]) == ("differs", "501.50", [ENTRY["id"]])


def test_bill_payment_label_requires_current_exact_review_and_never_changes_spending(finance):
    world, core, source, path, key = finance
    route = "/v1/finance/bill-payment"
    world.enable(core, "finance")
    bill = {**ENTRY, "id": "manual-fin-83456789-abcd-ef01-2345-678901234567", "kind": "planned_bill"}
    assert send(world, core, PATH, bill)[0] == 200 and send(world, core, PATH, ENTRY)[0] == 200
    before = send(world, core, "/v1/finance/summary")[1]
    row = before["planned_bills"][0]
    assert row["payment_state"] == "not_confirmed" and row["matching_expense_id"] == ENTRY["id"]
    assert [r["id"] for r in core._briefing_bills()["bills"]] == [bill["id"]]
    ask = {"id": bill["id"], "payment_review": row["payment_review"], "decision": "confirm"}
    assert send(world, core, route, ask, client="phone-device-0001")[0] == 403
    assert send(world, core, route, {**ask, "payment_review": "a" * 64})[0] == 409
    assert send(world, core, route, ask) == (200, {"id": bill["id"], "payment_state": "confirmed"})
    assert send(world, core, route, ask)[0] == 409
    confirmed = send(world, core, "/v1/finance/summary")[1]
    assert confirmed["transaction_count"] == before["transaction_count"] == 1
    assert confirmed["latest"]["total"] == before["latest"]["total"] == "500.25"
    assert confirmed["planned_bills"][0]["payment_state"] == "confirmed"
    assert core._briefing_bills()["bills"] == []
    reopened = RecordStore(path, key, frozenset({"finance"}))
    try:
        assert reopened.finance_for_review()[1][bill["id"]] == (ENTRY["id"], 1)
    finally:
        reopened.close()
    assert {ENTRY["id"], bill["id"]} == set(source.records)

    clear = {**ask, "decision": "clear", "payment_review": confirmed["planned_bills"][0]["payment_review"]}
    assert send(world, core, route, clear)[1]["payment_state"] == "not_confirmed"
    assert send(world, core, route, ask)[0] == 409  # a consent token from before clear never becomes valid again
    after = send(world, core, "/v1/finance/summary")[1]["planned_bills"][0]
    assert after["payment_state"] == "not_confirmed"
    assert send(world, core, route, {**ask, "payment_review": after["payment_review"]})[0] == 200

    assert send(world, core, PATH + "/remove", {"id": ENTRY["id"]})[0] == 200
    after_removal = send(world, core, "/v1/finance/summary")[1]
    assert after_removal["planned_bills"][0]["payment_state"] == "needs_review"
    assert [r["id"] for r in core._briefing_bills()["bills"]] == [bill["id"]]
    assert send(world, core, route, {**clear, "payment_review": after_removal["planned_bills"][0]["payment_review"]})[0] == 200
    assert send(world, core, PATH + "/remove", {"id": bill["id"]})[0] == 200


def test_bill_payment_does_not_commit_after_the_review_grant_is_withdrawn(finance, monkeypatch):
    world, core, source, _, _ = finance
    world.enable(core, "finance")
    bill = {**ENTRY, "id": "manual-fin-93456789-abcd-ef01-2345-678901234567", "kind": "planned_bill"}
    assert send(world, core, PATH, bill)[0] == 200 and send(world, core, PATH, ENTRY)[0] == 200
    row = send(world, core, "/v1/finance/summary")[1]["planned_bills"][0]
    ask = {"id": bill["id"], "payment_review": row["payment_review"], "decision": "confirm"}
    original = core.designation.commit_if_current

    def revoke_then_check(domain, grant, commit):
        core.designation.withdraw("finance", "withdraw-before-bill-payment-label-commit")
        return original(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", revoke_then_check)
    route = "/v1/finance/bill-payment"
    assert send(world, core, route, ask)[0] == 403
    assert source.finance_for_review()[1] == {}
    assert "planned_bills" not in send(world, core, "/v1/finance/summary")[1]
    world.enable(core, "finance")
    assert send(world, core, route, ask)[0] == 409  # an old grant cannot authorise the renewed grant


def test_saved_portfolio_is_an_explicit_encrypted_revision_bound_to_the_reviewed_file(finance):
    import hashlib

    world, core, source, path, key = finance
    route = "/v1/finance/portfolio/saved"
    clear = route + "/clear"
    preview_route = "/v1/finance/portfolio/preview"
    document = {
        "version": 1,
        "priced_on": "2026-10-12",
        "positions": [
            {
                "position_id": "pot-0001",
                "account_id": "PRIVATE_PORTFOLIO_FIXTURE",
                "pie_id": "test-pie",
                "instrument_id": "test-instrument",
                "currency": "EUR",
                "value_minor": 1250,
            }
        ],
    }
    digest = hashlib.sha256(json.dumps(document).encode()).hexdigest()
    assert send(world, core, route)[0] == 403
    world.enable(core, "finance")
    assert send(world, core, route, client="phone-device-0001")[0] == 403
    assert send(world, core, route) == (200, {"revision": 0, "preview": None})
    assert send(world, core, preview_route, document)[1]["snapshot_sha256"] == digest
    assert send(world, core, route) == (200, {"revision": 0, "preview": None})  # preview never writes by itself

    target = f"{route}?revision=0&review={digest}"
    edited = {**document, "positions": [{**document["positions"][0], "value_minor": 950}]}
    assert send(world, core, target, edited)[0] == 409
    status, saved = send(world, core, target, document)
    assert status == 200 and saved["revision"] == 1
    assert saved["preview"]["snapshot_sha256"] == digest and saved["preview"]["total_minor"] == 1250
    assert send(world, core, target, document)[0] == 409
    assert send(world, core, route) == (200, saved)
    assert b"PRIVATE_PORTFOLIO_FIXTURE" not in path.read_bytes()
    reopened = RecordStore(path, key, frozenset({"finance"}))
    try:
        version, raw = reopened.saved_portfolio()
        assert version == 1 and json.loads(raw) == document
    finally:
        reopened.close()
    assert source.records == {}  # saved portfolio positions never become movements in the transaction ledger
    assert send(world, core, clear, {"revision": 0})[0] == 409
    assert send(world, core, clear, {"revision": 1}) == (200, {"revision": 2, "preview": None})
    assert send(world, core, target, document)[0] == 409  # not replayable after the explicit removal
    core.designation.withdraw("finance", "withdraw-saved-portfolio")
    assert send(world, core, route)[0] == 403


def test_saving_a_portfolio_cannot_commit_after_finance_withdrawal(finance, monkeypatch):
    import hashlib

    world, core, source, _, _ = finance
    world.enable(core, "finance")
    body = {"version": 1, "priced_on": "2026-10-12", "positions": []}
    digest = hashlib.sha256(json.dumps(body).encode()).hexdigest()
    original = core.designation.commit_if_current

    def revoke_then_check(domain, grant, commit):
        core.designation.withdraw("finance", "withdraw-before-saving-portfolio")
        return original(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", revoke_then_check)
    route = f"/v1/finance/portfolio/saved?revision=0&review={digest}"
    assert send(world, core, route, body)[0] == 403
    assert source.saved_portfolio() == (0, None)


def test_summary_discloses_omissions_and_older_transaction_is_still_available(finance, monkeypatch):
    from atlas_core import service
    from atlas_core.records import Record

    world, core, source, _, _ = finance
    for limit in ("FINANCE_MONTH_LIMIT", "FINANCE_BUDGET_LIMIT", "FINANCE_STATEMENT_LIMIT"):
        monkeypatch.setattr(service, limit, 1)
    world.enable(core, "finance")
    previous = {**ENTRY, "id": "manual-fin-a3456789-abcd-ef01-2345-678901234567", "date": "2026-09-10"}
    assert send(world, core, PATH, ENTRY)[0] == 200 and send(world, core, PATH, previous)[0] == 200
    for category in ("groceries", "transport"):
        source._store.create(
            Record(
                "budget-" + category,
                "finance",
                "2026-10-01",
                category,
                {
                    "amount": "500.00",
                    "currency": "INR",
                    "kind": "budget",
                    "category": category,
                    "period": "monthly",
                },
            )
        )
    for start, end in (("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31")):
        source._store.create(
            Record(
                "statement-" + end,
                "finance",
                end,
                end,
                {
                    "amount": "500.00",
                    "opening": "1000.25",
                    "currency": "INR",
                    "kind": "statement",
                    "period_start": start,
                    "period_end": end,
                },
            )
        )
    status, summary = send(world, core, "/v1/finance/summary")
    assert status == 200 and summary["omitted_counts"] == {"statements": 1, "budgets": 1, "months": 1}
    assert [row["month"] for row in summary["months"]] == ["2026-10"]
    assert summary["transaction_count"] == 2 and len(source.records) == 6
    show_older = send(world, core, "/v1/finance/month-evidence", {"month": "2026-09", "currency": "INR"})[1]
    assert show_older["rows"][0]["record_id"] == previous["id"]


def test_signed_finance_keeps_six_decimal_positions_in_storage_totals_and_exact_statement_input(finance):
    from atlas_core import contracts
    from atlas_core.finance_calc import reconcile_statement, transactions

    world, core, _, path, key = finance
    world.enable(core, "finance")
    expense = {**ENTRY, "amount": "1.234567", "currency": "BHD"}
    income = {**expense, "id": "manual-fin-83456789-ABCD-EF01-2345-678901234567", "kind": "income", "amount": "2.345678"}
    other = {**expense, "id": "manual-fin-93456789-ABCD-EF01-2345-678901234567", "currency": "JPY", "amount": "500.00"}
    for row in (expense, income, other):
        assert send(world, core, PATH, row)[1]["status"] == "saved"
    status, summary = send(world, core, "/v1/finance/summary")
    assert status == 200 and summary["state"] == "ready"
    contracts.validate("FinanceSummary", summary, "1.1")
    assert {"currency": "BHD", "month": "2026-10", "income": "2.345678", "expense": "1.234567", "net": "1.111111"} in [
        {k: v for k, v in row.items() if k != "record_ids"} for row in summary["cash_flow"]
    ]
    assert {"currency": "JPY", "month": "2026-10", "income": "0.00", "expense": "500.00", "net": "-500.00"} in [
        {k: v for k, v in row.items() if k != "record_ids"} for row in summary["cash_flow"]
    ]
    reopened = RecordStore(path, key, frozenset({"finance"}))
    try:
        reloaded = StoredRecords(reopened, "finance")
        assert reloaded.records[expense["id"]].fields["amount"] == "1.234567"
        check = reconcile_statement(transactions(reloaded.records.values()), "2026-10-01", "2026-10-31", "5.000001", "6.111112", "BHD")
        assert check.matched and str(check.computed_closing) == "6.111112"
    finally:
        reopened.close()


def test_owner_revocation_at_finance_commit_keeps_no_row_or_receipt(finance, monkeypatch):
    world, core, source, _, _ = finance
    world.enable(core, "finance")
    original = core.designation.commit_if_current

    def revoke_then_check(domain, grant, commit):
        world.clients.revoke("client-mac-0001")
        return original(domain, grant, commit)

    monkeypatch.setattr(core.designation, "commit_if_current", revoke_then_check)
    status, error = send(world, core, PATH, ENTRY)
    assert status == 403 and error["code"] == "forbidden"
    assert source.records == {} and source._store.latest_seq() == 0


def test_finance_grant_replacement_at_receipt_returns_no_private_id_and_replay_is_safe(finance, monkeypatch):
    world, core, source, _, _ = finance
    world.enable(core, "finance")
    reply = core.api._reply

    def replace_before_reply(status, value, name, version="1.0"):
        encoded = reply(status, value, name, version)
        if name == "OwnerFinanceReceipt":
            core.designation.withdraw("finance", "withdraw-before-bookkeeping-receipt")
            world.enable(core, "finance")
        return encoded

    with monkeypatch.context() as context:
        context.setattr(core.api, "_reply", replace_before_reply)
        status, result = send(world, core, PATH, ENTRY)
    assert status == 403 and result["code"] == "source_denied" and ENTRY["id"] not in repr(result)
    assert len(source.records) == 1
    assert send(world, core, PATH, ENTRY) == (200, {"id": ENTRY["id"], "status": "already_saved"})
    assert len(source.records) == 1


def test_saved_portfolio_does_not_send_an_old_grants_snapshot_after_encoding(finance, monkeypatch):
    from hashlib import sha256

    world, core, source, _, _ = finance
    world.enable(core, "finance")
    path = "/v1/finance/portfolio/saved"
    document = {"version": 1, "priced_on": "2026-10-12", "positions": []}
    digest = sha256(json.dumps(document).encode()).hexdigest()
    assert send(world, core, path + f"?revision=0&review={digest}", document)[0] == 200
    reply = core.api._reply

    def replace_before_reply(status, value, name, version="1.0"):
        encoded = reply(status, value, name, version)
        if name == "PortfolioSaved":
            core.designation.withdraw("finance", "withdraw-before-portfolio-receipt")
            world.enable(core, "finance")
        return encoded

    monkeypatch.setattr(core.api, "_reply", replace_before_reply)
    status, error = send(world, core, path)
    assert status == 403 and error["code"] == "source_denied"
    assert "preview" not in error and "revision" not in error
    assert source.saved_portfolio() == (1, json.dumps(document).encode())


def test_regional_civil_days_and_exact_currencies_survive_signed_local_roundtrip(finance):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    world, core, source, _, _ = finance
    world.enable(core, "finance")
    occurred = datetime(2026, 11, 18, 19, 0, tzinfo=UTC)
    amounts = {
        "Europe/Amsterdam": ("EUR", "12.345678", "2026-11-18"),
        "Asia/Kolkata": ("INR", "12.345678", "2026-11-19"),
    }
    for index, (zone, (currency, amount, day)) in enumerate(amounts.items()):
        assert occurred.astimezone(ZoneInfo(zone)).date().isoformat() == day
        row = ENTRY | {"id": f"manual-fin-23456789-ABCD-EF01-2345-67890123456{index}", "date": day, "currency": currency, "amount": amount}
        assert send(world, core, PATH, row)[0] == 200
        assert send(world, core, PATH, row | {"amount": "12,345678"})[0] == 400
    assert {(row.fields["currency"], row.fields["amount"], row.date) for row in source.records.values()} == set(amounts.values())
    status, shown = send(world, core, "/v1/finance/summary")
    assert status == 200
    assert {(row["currency"], row["expense"]) for row in shown["cash_flow"]} == {("INR", "12.345678"), ("EUR", "12.345678")}


def test_a_non_numeric_amount_is_refused_as_invalid_request_not_as_a_decimal_error():
    # The API checks the amount pattern first; the core must refuse on its own too (defence in depth).
    from atlas_core.finance_entry import owner_finance_entry

    body = {"id": "x", "date": "2026-12-01", "amount": "abc", "currency": "GBP", "kind": "expense", "category": "food", "description": "shop"}
    for amount in ("abc", "NaN", "Infinity"):
        with pytest.raises(CoreError) as refused:
            owner_finance_entry(None, {**body, "amount": amount}, today=date(2026, 12, 20), commit_if_permitted=lambda _: True)
        assert refused.value.code == "invalid_request"
