"""Owner-only recovery of exact approval drafts (atlas_core.approval_queue): empty, refused, never auto-run."""

from conftest import KEY

from atlas_core.actions import ActionGateway, Outcome
from atlas_core.approval_queue import ApprovalQueue
from atlas_core.recordstore import RecordStore


def queue(tmp_path):
    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    return ApprovalQueue(ActionGateway(), store, lambda connector: None)


def test_an_empty_queue_lists_nothing_and_is_not_truncated(tmp_path):
    assert queue(tmp_path).list() == {"items": [], "truncated": False}


def test_a_draft_is_never_captured_without_an_approval_id(tmp_path):
    outcome = Outcome("needs_approval", "category_spend")
    assert queue(tmp_path).capture("calendar.create", outcome, scope="") is False


def test_an_unknown_approval_needs_a_saved_draft_when_one_is_required(tmp_path):
    assert queue(tmp_path).may_use("no-such-approval", require_draft=True) is False


def test_an_unknown_local_approval_without_a_draft_is_allowed_only_when_no_draft_is_required(tmp_path):
    assert queue(tmp_path).may_use("no-such-approval") is True


def test_reviewing_an_unknown_approval_returns_nothing(tmp_path):
    assert queue(tmp_path).review("no-such-approval") is None
