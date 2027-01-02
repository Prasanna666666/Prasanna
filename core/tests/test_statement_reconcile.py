"""A signed local statement reconciliation never infers an ambiguous match or FX trade."""

import json
from datetime import UTC, datetime

from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.identity import sign_request

PATH = "/v1/finance/statement-reconcile"
ROW = {"id": "bank-a", "booked_on": "2026-12-01", "currency": "EUR", "amount_minor": -1234, "reference": "fixture-p-001"}


def test_signed_reconciliation_counts_only_exact_single_matches_and_keeps_duplicates_unresolved(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        fallback = {**ROW, "reference": "fixture-p-002"}
        body = {
            "statement": [ROW, {**fallback, "id": "bank-b"}, {**fallback, "id": "bank-c"}],
            "ledger": [{**ROW, "id": "ledger-a"}, {**fallback, "id": "ledger-b"}, {**ROW, "id": "ledger-c", "currency": "USD"}],
        }
        validate("StatementReconciliationRequest", body, "1.1")
        raw = json.dumps(body).encode()
        owner = sign_request(w.key, "client-mac-0001", "POST", PATH, raw, w.clock(), version="1.1")
        phone = sign_request(w.device_key, "phone-device-0001", "POST", PATH, raw, w.clock(), version="1.1")
        assert core.api.handle(Request("POST", PATH, phone, raw)).status == 403
        response = core.api.handle(Request("POST", PATH, owner, raw))
        assert response.status == 200
        report = json.loads(response.body)
        validate("StatementReconciliation", report, "1.1")
        assert report == {
            "matched": [{"statement_id": "bank-a", "ledger_id": "ledger-a"}],
            "only_statement": [],
            "only_ledger": ["ledger-c"],
            "ambiguous": [{"statement_ids": ["bank-b", "bank-c"], "ledger_ids": ["ledger-b"]}],
        }
        assert b"fixture-p-002" not in response.body
        for bad in ({"statement": [ROW, ROW], "ledger": []}, {"statement": [{**ROW, "amount_minor": 12.34}], "ledger": []}):
            payload = json.dumps(bad).encode()
            headers = sign_request(w.key, "client-mac-0001", "POST", PATH, payload, w.clock(), version="1.1")
            assert core.api.handle(Request("POST", PATH, headers, payload)).status == 400
    finally:
        w.close()
