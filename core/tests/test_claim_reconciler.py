"""UC-L10: disagreeing agents are shown as a conflict; claims are never averaged or silently chosen."""

from atlas_core.claim_reconciler import Claim, reconcile


def test_agents_that_agree_with_evidence_give_one_agreed_value():
    result = reconcile([Claim("a", 460.0, ("doc-1",)), Claim("b", 460.0, ("mail-2",))])
    assert result == {"status": "agreed", "value": 460.0, "agents": ["a", "b"]}


def test_disagreeing_agents_are_exposed_as_a_conflict_and_not_averaged():
    result = reconcile([Claim("a", 460.0, ("doc-1",)), Claim("b", 495.0, ("mail-2",))])
    assert result["status"] == "conflict"
    assert [c["value"] for c in result["claims"]] == [460.0, 495.0]
    assert 477.5 not in [c["value"] for c in result["claims"]]


def test_a_claim_without_evidence_cannot_make_the_result_agreed():
    result = reconcile([Claim("a", 460.0, ("doc-1",)), Claim("b", 460.0, ())])
    assert result["status"] == "conflict" and result["unsupported"] == ["b"]


def test_no_claims_is_reported_as_such():
    assert reconcile([]) == {"status": "no_claims"}
