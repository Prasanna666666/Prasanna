"""Batch 16: the dates page's approval Continue grants the approval through the Core and then retries the close, and the owner can repair
a held occasion record from the page (POST /v1/occasions/held/repair). Synthetic data only; the Core is a stub."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_occasions_web as web

APPROVE = "/v1/actions/approve"
REPAIR = "/v1/occasions/held/repair"
LIST = {
    "today": "2026-11-20",
    "commitments": [],
    "held": [{"memory_id": "mem-aaaaaaaaaaaaaaaa", "reason": "edited"}],
    "needs_review": 1,
}


class Core:
    def __init__(self, approve_answer=None, done_answer=None):
        self.calls = []
        self.approve_answer = approve_answer if approve_answer is not None else {"granted": True}
        self.done_answer = done_answer if done_answer is not None else {"closed": True}

    def fetch(self, path):
        if path == web.PREFERENCES_PATH:
            return {"preferences": []}
        if path == web.DRAFTS_PATH:
            return {"drafts": []}
        return LIST if path == web.LIST_PATH else None

    def post(self, path, body):
        self.calls.append((path, body))
        if path == APPROVE:
            return self.approve_answer
        if path == web.DONE_PATH:
            return self.done_answer
        return {"repaired": True}


def test_the_core_link_allows_the_approval_grant_and_the_held_repair():
    assert APPROVE in atlas_core_link.POST_PATHS
    assert REPAIR in atlas_core_link.POST_PATHS
    assert web.APPROVE_PATH == APPROVE and web.REPAIR_PATH == REPAIR
    assert web.POST_PATHS <= atlas_core_link.POST_PATHS


def test_continue_grants_the_approval_and_then_retries_the_close():
    core = Core()
    status, html = web.handle(
        web.APPROVE_PATH,
        {"approval_id": "appr-0123456789", "memory_id": "mem-0123456789abcdef"},
        core.post,
        core.fetch,
    )
    assert status == 200
    assert core.calls == [
        (APPROVE, {"approval_id": "appr-0123456789"}),
        (web.DONE_PATH, {"memory_id": "mem-0123456789abcdef", "approval_id": "appr-0123456789"}),
    ]
    assert b"Done." in html


def test_continue_does_not_retry_the_close_when_the_approval_is_not_granted():
    core = Core(approve_answer={"granted": False})
    _, html = web.handle(web.APPROVE_PATH, {"approval_id": "appr-0123456789", "memory_id": "mem-0123456789abcdef"}, core.post, core.fetch)
    assert [p for p, _ in core.calls] == [APPROVE]
    assert b"Nothing has been closed" in html or b"The Core did not accept" in html


def test_the_approval_card_continue_control_posts_to_the_grant_route():
    class Pending(Core):
        def post(self, path, body):
            self.calls.append((path, body))
            return {"status": "needs_approval", "approval_id": "appr-0123456789"}

    core = Pending()
    _, html = web.handle(web.DONE_PATH, {"memory_id": "mem-0123456789abcdef"}, core.post, core.fetch)
    text = html.decode()
    assert f"action='{APPROVE}'" in text
    assert "name='approval_id' value='appr-0123456789'" in text


def test_the_held_repair_form_sends_the_owner_fields_to_the_repair_route():
    core = Core()
    _, html = web.handle(
        web.REPAIR_PATH,
        {"memory_id": "mem-aaaaaaaaaaaaaaaa", "expected_version": "2", "person": "Sam", "kind": "Birthday", "on": "2026-12-02", "yearly": "true"},
        core.post,
        core.fetch,
    )
    assert core.calls == [
        (REPAIR, {"memory_id": "mem-aaaaaaaaaaaaaaaa", "expected_version": 2, "person": "Sam", "kind": "birthday", "on": "2026-12-02", "yearly": True})
    ]
    assert b"Held record repaired" in html


def test_a_repair_with_a_missing_or_non_number_version_is_refused_without_a_core_call():
    core = Core()
    web.handle(web.REPAIR_PATH, {"memory_id": "mem-aaaaaaaaaaaaaaaa", "person": "Sam", "kind": "birthday", "on": "2026-12-02"}, core.post, core.fetch)
    web.handle(
        web.REPAIR_PATH,
        {"memory_id": "mem-aaaaaaaaaaaaaaaa", "expected_version": "x", "person": "Sam", "kind": "birthday", "on": "2026-12-02"},
        core.post,
        core.fetch,
    )
    assert core.calls == []


def test_the_held_list_shows_a_repair_control_with_the_fields_the_core_needs():
    core = Core()
    text = web.page(core.post, core.fetch).decode()
    assert f"action='{REPAIR}'" in text
    for field in ("memory_id", "expected_version", "person", "kind", "on"):
        assert f"name='{field}'" in text
