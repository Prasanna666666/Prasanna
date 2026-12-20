"""Statement reconciliation input contract (atlas_core.statement_reconcile)."""

import json
from datetime import date

import pytest

from atlas_core.statement_reconcile import SnapshotError, reconcile_statement

TODAY = date(2026, 12, 20)


def test_a_document_that_is_not_json_is_refused():
    with pytest.raises(SnapshotError) as refused:
        reconcile_statement(b"{not json", TODAY)
    assert str(refused.value) == "invalid_statement"


def test_a_document_without_statement_and_ledger_keys_is_refused():
    with pytest.raises(SnapshotError) as refused:
        reconcile_statement(json.dumps({"statement": []}).encode(), TODAY)
    assert str(refused.value) == "invalid_statement"


def test_a_document_with_both_sides_empty_reports_nothing_to_match():
    result = reconcile_statement(json.dumps({"statement": [], "ledger": []}).encode(), TODAY)
    assert result["matched"] == [] and result["only_statement"] == [] and result["only_ledger"] == []
    assert result["ambiguous"] == []
