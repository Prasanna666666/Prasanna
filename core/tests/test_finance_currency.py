"""Signed Finance summary separates currencies and never relabels recorded amounts."""

import json

import pytest
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.records import InMemoryRecords, Record


def summary(world, core, path):
    headers = sign_request(world.key, "client-mac-0001", "GET", path, b"", world.clock(), version="1.1")
    reply = core.api.handle(Request("GET", path, headers, b""))
    return reply.status, json.loads(reply.body)


def test_finance_summary_preserves_currency_and_never_compares_unlike_months(tmp_path):
    def expense(item, day, amount, currency):
        return Record(
            item,
            "finance",
            day,
            "Synthetic expense",
            {
                "amount": amount,
                "currency": currency,
                "kind": "expense",
                "category": "groceries",
            },
        )

    world = DomainWorld(tmp_path)
    source = InMemoryRecords("finance")
    world.sources["finance"] = source
    core = world.build()
    try:
        world.enable(core, "finance")
        path = "/v1/finance/summary"
        source.put(expense("india-oct", "2026-10-12", "400.00", "INR"))
        status, first = summary(world, core, path)
        assert status == 200 and first["currency"] == "INR" and first["latest"]["total"] == "400.00"
        source.put(expense("india-nov", "2026-11-12", "600.00", "INR"))
        source.put(expense("eu-nov", "2026-11-12", "30.00", "EUR"))
        source.put(expense("eu-dec", "2026-12-10", "50.00", "EUR"))
        status, mixed = summary(world, core, path)
        assert status == 200 and mixed["currency"] == "EUR"
        assert [(r["month"], r["total"]) for r in mixed["months"]] == [("2026-11", "30.00"), ("2026-12", "50.00")]
        assert mixed["latest"]["delta"] == "20.00" and mixed["latest"]["previous_total"] == "30.00"
        assert mixed["other_currencies"] == [{"currency": "INR", "month": "2026-11", "total": "600.00"}]
        assert mixed["cash_flow"] == [
            {"currency": "EUR", "month": "2026-12", "income": "0.00", "expense": "50.00", "net": "-50.00", "record_ids": ["eu-dec"]},
            {"currency": "INR", "month": "2026-11", "income": "0.00", "expense": "600.00", "net": "-600.00", "record_ids": ["india-nov"]},
        ]
        assert mixed["more_cash_flow"] is False

        core.designation.withdraw("finance", "withdraw-mixed-currency")
        _, denied = summary(world, core, path)
        assert denied["state"] == "denied" and "other_currencies" not in denied and "cash_flow" not in denied
    finally:
        world.close()


def test_core_wiring_never_reads_sensitive_records_before_its_signed_grant(tmp_path):
    class CountReads(InMemoryRecords):
        reads = 0

        def __getattribute__(self, name):
            if name == "records":
                self.reads += 1
            return super().__getattribute__(name)

    world = DomainWorld(tmp_path)
    finance, health = CountReads("finance"), CountReads("health")
    world.sources.update(finance=finance, health=health)
    core = world.build()
    try:
        assert finance.reads == health.reads == 0
        assert summary(world, core, "/v1/finance/summary")[1]["state"] == "denied"
        assert summary(world, core, "/v1/health/summary")[1]["state"] == "denied"
        assert finance.reads == health.reads == 0
        world.enable(core, "finance")
        assert summary(world, core, "/v1/finance/summary")[1]["state"] == "empty"
        assert finance.reads == 1 and health.reads == 0
    finally:
        world.close()


def test_signed_finance_view_shows_observed_recurring_charges_only_while_authorized(tmp_path):
    world = DomainWorld(tmp_path)
    source = InMemoryRecords("finance")
    world.sources["finance"] = source
    core = world.build()
    try:
        path = "/v1/finance/summary"

        def entry(id, day, merchant, code="EUR", amount="19.50"):
            source.put(
                Record(
                    id,
                    "finance",
                    day,
                    "Synthetic expense",
                    {
                        "amount": amount,
                        "currency": code,
                        "kind": "expense",
                        "category": "utilities",
                        "merchant": merchant,
                    },
                )
            )

        for month in (1, 2, 3):
            day = f"2026-{month:02d}-10"
            entry(f"broadband-{month}", day, "Sample Broadband")
            entry(f"frequent-{month}", day, "Sample Frequent Shop")
        entry("frequent-again", "2026-03-19", "Sample Frequent Shop")
        entry("unlike-unit", "2026-04-10", "Sample Broadband", code="INR")
        entry("different-price", "2026-04-11", "Sample Broadband", amount="25.50")
        assert "recurring_charges" not in summary(world, core, path)[1]
        world.enable(core, "finance")
        status, result = summary(world, core, path)
        assert status == 200 and result["recurring_charges"] == [
            {
                "currency": "EUR",
                "merchant": "Sample Broadband",
                "amount": "19.50",
                "first_day": "2026-01-10",
                "last_day": "2026-03-10",
                "months": 3,
                "record_ids": ["broadband-1", "broadband-2", "broadband-3"],
            },
        ]
        assert result["more_recurring_charges"] is False
        core.designation.withdraw("finance", "withdraw-recurring-charges")
        assert "recurring_charges" not in summary(world, core, path)[1]
    finally:
        world.close()


def test_migrated_refunds_appear_separately_and_no_statement_calculation_is_claimed(tmp_path):
    import sqlite3

    from test_migration import legacy

    from atlas_core.migration import migrate

    world = DomainWorld(tmp_path)
    source = InMemoryRecords("finance")
    origin = legacy(tmp_path / "archive.db", [(1, "2026-10-12", 2000, "expense", "shopping", ""), (2, "2026-10-15", 700, "income", "refund", "")])
    with sqlite3.connect(origin) as conn:
        conn.execute("ALTER TABLE transactions ADD COLUMN refund_of INTEGER")
        conn.execute("UPDATE transactions SET refund_of=1 WHERE id=2")
    assert migrate(origin, source).ok
    assert source.records["legacy-tx-2"].fields["legacy_refund_of"] == "legacy-tx-1"
    values = {"amount": "87.00", "currency": "EUR", "opening": "100.00", "kind": "statement"}
    source.put(Record("st-oct", "finance", "2026-10-31", "Statement", values | {"period_start": "2026-10-01", "period_end": "2026-10-31"}))
    world.sources["finance"] = source
    core = world.build()
    try:
        world.enable(core, "finance")
        status, out = summary(world, core, "/v1/finance/summary")
        assert status == 200 and out["latest"]["total"] == "20.00"
        assert out["cash_flow"] == [
            {
                "currency": "EUR",
                "month": "2026-10",
                "income": "0.00",
                "expense": "20.00",
                "refunds": "7.00",
                "net": "-13.00",
                "record_ids": ["legacy-tx-1", "legacy-tx-2"],
            }
        ]
        [statement] = out["statements"]
        assert statement["closing"] == "87.00" and statement["state"] == "archive_scope_incomplete"
        assert statement["computed_closing"] is None and not statement["transaction_ids"]
        core.designation.withdraw("finance", "withdraw-archived-refunds")
        assert "cash_flow" not in summary(world, core, "/v1/finance/summary")[1]
    finally:
        world.close()


def test_migrated_finance_documents_stay_archived_without_becoming_payments_or_model_evidence(tmp_path):
    import sqlite3

    from conftest import KEY
    from test_migration import legacy

    from atlas_core.migration import migrate
    from atlas_core.records import as_message, render
    from atlas_core.recordstore import RecordStore, StoredRecords

    world = DomainWorld(tmp_path)
    origin = legacy(tmp_path / "finance-export.db")
    with sqlite3.connect(origin) as conn:
        conn.execute(
            "CREATE TABLE finance_docs(sha256 TEXT PRIMARY KEY, title TEXT, doc_date TEXT, due_date TEXT, total_minor INTEGER, vat_minor INTEGER, currency TEXT)"
        )
        conn.executemany(
            "INSERT INTO finance_docs VALUES (?,?,?,?,?,?,?)",
            [
                ("a" * 64, "Synthetic invoice", "2026-10-12", "2026-11-01", 123456, 21456, "EUR"),
                ("b" * 64, "Other synthetic document", "2026-10-15", None, 15000, None, "INR"),
                ("c" * 64, "Undated in the original", None, None, 1337, None, None),
                ("d" * 64, "Unpriced in the original", "2026-10-10", None, None, None, "EUR"),
                ("e" * 64, "Only a title", None, None, None, None, None),
            ],
        )
    before = origin.read_bytes()
    target = tmp_path / "owner-finance.db"
    store = RecordStore(target, KEY + "f", frozenset({"finance"}))
    try:
        archived = migrate(origin, StoredRecords(store, "finance"))
        assert archived.ok and archived.unmigrated_document_rows == 0
        assert ("finance_docs", 5) in archived.tables
        assert origin.read_bytes() == before
    finally:
        store.close()
    store = RecordStore(target, KEY + "f", frozenset({"finance"}))
    try:
        world.sources["finance"] = StoredRecords(store, "finance")
        core = world.build()
        world.enable(core, "finance")
        path = "/v1/finance/summary"
        status, out = summary(world, core, path)
        assert status == 200 and out["transaction_count"] == 4 and out["latest"]["total"] == "412.60"
        listed = out["historical_documents"]
        assert [(d.get("currency"), d.get("amount")) for d in listed] == [("INR", "150.00"), ("EUR", "1234.56"), ("EUR", None), (None, None), (None, "13.37")]
        assert all("date" not in row for row in listed[3:]) and world.sources["finance"].read("legacy-doc-" + "c" * 64) is None
        assert listed[1]["vat"] == "214.56" and listed[1]["due_date"] == "2026-11-01"
        assert not out["more_historical_documents"] and out["historical_documents_count"] == 5 and "planned_bills" not in out
        stored = store.get("legacy-doc-" + "a" * 64).record
        assert as_message(stored)["subject"] == "Archived Finance document"
        evidence = render(stored)
        assert "Synthetic invoice" not in evidence
        assert "not checked against the original" in evidence and "1234.56" not in evidence and "214.56" not in evidence
        core.designation.withdraw("finance", "withdraw-archived-documents")
        assert "historical_documents" not in summary(world, core, path)[1]
    finally:
        world.close()
        store.close()


def test_legacy_same_currency_transactions_cannot_create_a_false_account_match(tmp_path):
    import sqlite3

    from test_migration import legacy

    from atlas_core.migration import migrate

    origin = legacy(tmp_path / "ambiguous-accounts.db", [(1, "2026-10-12", 2000, "expense", "shopping", "")])
    now = "2026-10-31"
    with sqlite3.connect(origin) as conn:
        conn.execute("CREATE TABLE statement_files (sha256, account, period_start, period_end, opening_minor, closing_minor)")
        conn.executemany(
            "INSERT INTO statement_files VALUES (?,?,?,?,?,?)",
            [
                ("a" * 64, "Synthetic account A", "2026-10-01", now, 10000, 8000),
                ("b" * 64, "Synthetic account B", "2026-10-01", now, 90000, 90000),
                ("c" * 64, "", None, None, None, None),
            ],
        )
    snapshot = origin.read_bytes()
    source = InMemoryRecords("finance")
    result = migrate(origin, source)
    assert result.ok and result.unmigrated_statement_file_rows == 1
    assert origin.read_bytes() == snapshot
    world = DomainWorld(tmp_path)
    world.sources["finance"] = source
    core = world.build()
    try:
        world.enable(core, "finance")
        status, response = summary(world, core, "/v1/finance/summary")
        assert status == 200 and response["latest"]["total"] == "20.00"
        statements = response["statements"]
        assert {s["closing"] for s in statements} == {"80.00", "900.00"}
        assert all(s["state"] == "archive_scope_incomplete" for s in statements)
        assert all(s["computed_closing"] is None and s["difference"] is None for s in statements)
        assert all(s["transaction_count"] == 0 and not s["transaction_ids"] for s in statements)
        assert "Synthetic account" not in repr(response)
    finally:
        world.close()


@pytest.mark.parametrize("domain, contract", [("finance", "FinanceSummary"), ("health", "HealthSummary")])
@pytest.mark.parametrize("change", ["grant_replacement", "owner_revocation"])
def test_summary_does_not_deliver_sensitive_values_after_late_authority_loss(tmp_path, monkeypatch, domain, contract, change):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, domain)
        path = f"/v1/{domain}/summary"
        before, data = summary(world, core, path)
        assert before == 200 and data["state"] == "ready"
        original_reply = core.api._reply

        def revoke_during_encoding(status, value, name, version="1.0"):
            reply = original_reply(status, value, name, version)
            if name == contract:
                if change == "grant_replacement":
                    core.designation.withdraw(domain, "withdraw-at-summary-serialization")
                    world.enable(core, domain)
                else:
                    world.clients.revoke("client-mac-0001")
            return reply

        monkeypatch.setattr(core.api, "_reply", revoke_during_encoding)
        code, result = summary(world, core, path)
        assert code == 403
        assert result["code"] == ("source_denied" if change == "grant_replacement" else "forbidden")
        assert "latest" not in result and "measures" not in result and "cash_flow" not in result
    finally:
        world.close()


def test_archived_finance_exact_coverage_counts_unique_records_and_never_leaves_withdrawn_scope(tmp_path):
    world = DomainWorld(tmp_path)
    source = InMemoryRecords("finance")
    try:
        for i in range(32):
            amounts = {"amount": "40.00", "currency": "INR"}
            source.put(Record(f"legacy-doc-{i:064x}", "finance", "2026-10-12", "Synthetic archived invoice", amounts | {"kind": "historical_document"}))
            source.put(
                Record(
                    f"legacy-holding-{i}",
                    "finance",
                    "2026-10-12",
                    "Synthetic archived holding",
                    amounts | {"kind": "historical_holding", "category": "investment"},
                )
            )
        world.sources["finance"] = source
        core = world.build()
        path = "/v1/finance/summary"
        world.enable(core, "finance")
        status, out = summary(world, core, path)
        assert status == 200 and out["state"] == "empty"
        for area in ("historical_documents", "historical_holdings"):
            assert out[area + "_count"] == 32 and len(out[area]) == 30 and out["more_" + area]
        core.designation.withdraw("finance", "withdraw-archived-counts")
        _, withheld = summary(world, core, path)
        assert not any(key.startswith("historical_") for key in withheld)
    finally:
        world.close()


def test_archive_paging_reaches_all_records_under_one_exact_owner_grant(tmp_path, monkeypatch):
    from test_finance_entry import send

    from atlas_core import finance_calc

    monkeypatch.setattr(finance_calc, "ARCHIVE_PAGE_SIZE", 2)
    world = DomainWorld(tmp_path)
    source = InMemoryRecords("finance")
    try:
        for index in range(5):
            source.put(
                Record(
                    f"legacy-doc-{index:064x}",
                    "finance",
                    "2026-10-12",
                    "Synthetic old document",
                    {"kind": "historical_document", "amount": "40.00", "currency": "INR"},
                )
            )
        world.sources["finance"] = source
        core = world.build()
        path, query = "/v1/finance/archive", {"archive": "document_amounts"}
        assert send(world, core, path, query) == (200, {"state": "denied"})
        world.enable(core, "finance")
        world.clients.register("phone-device-0001", world.key.public_key(), owner=False)
        assert send(world, core, path, query, client="phone-device-0001")[0] == 403
        assert send(world, core, path, {"archive": "unknown"})[0] == 400
        assert send(world, core, path, {**query, "cursor": "-1:malformed"})[0] == 400
        status, first = send(world, core, path, query)
        assert status == 200 and (first["total"], first["offset"], first["previous"]) == (5, 0, None)
        assert [row["id"] for row in first["rows"]] == [f"legacy-doc-{i:064x}" for i in [4, 3]]
        second = send(world, core, path, {**query, "cursor": first["next"]})[1]
        assert [row["id"] for row in second["rows"]] == [f"legacy-doc-{i:064x}" for i in [2, 1]]
        last = send(world, core, path, {**query, "cursor": second["next"]})[1]
        assert [row["id"] for row in last["rows"]] == [f"legacy-doc-{0:064x}"] and last["next"] is None
        assert send(world, core, path, {**query, "cursor": last["previous"]})[1] == second
        assert send(world, core, path, {"archive": "holdings", "cursor": first["next"]}) == (200, {"state": "changed"})

        changed = source.records[f"legacy-doc-{0:064x}"]
        source.put(Record(changed.record_id, changed.domain, changed.date, "Updated title", changed.fields))
        assert send(world, core, path, {**query, "cursor": first["next"]}) == (200, {"state": "changed"})
        fresh = send(world, core, path, query)[1]
        core.designation.withdraw("finance", "withdraw-fixture-archive")
        assert send(world, core, path, {**query, "cursor": fresh["next"]}) == (200, {"state": "denied"})
        world.enable(core, "finance")
        assert send(world, core, path, {**query, "cursor": fresh["next"]}) == (200, {"state": "changed"})
    finally:
        world.close()


def test_archive_withdrawal_after_projection_withholds_all_counts_and_rows(tmp_path, monkeypatch):
    from test_finance_entry import send

    from atlas_core import service

    world = DomainWorld(tmp_path)
    try:
        world.sources["finance"] = InMemoryRecords(
            "finance",
            [
                Record(
                    "legacy-holding-5",
                    "finance",
                    "2026-10-12",
                    "Synthetic archived holding",
                    {"kind": "historical_holding", "category": "investment", "amount": "40.00", "currency": "EUR"},
                )
            ],
        )
        core = world.build()
        world.enable(core, "finance")
        original = service.finance_archive_page

        def withdraw(*args):
            current = original(*args)
            assert current["total"] == 1
            core.designation.withdraw("finance", "withdraw-fixture-archive-after-projection")
            return current

        monkeypatch.setattr(service, "finance_archive_page", withdraw)
        assert send(world, core, "/v1/finance/archive", {"archive": "holdings"}) == (200, {"state": "denied"})
    finally:
        world.close()
