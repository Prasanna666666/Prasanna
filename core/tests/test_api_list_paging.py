"""API design audit item 1: the four owner lists that used to stop at a cap (memory deletions, pending approvals, approval decisions and goals) now take an
opaque `cursor` and return `next_cursor` whenever `truncated` is true. Every page is validated against the API 1.1 contract. Synthetic data only."""

from __future__ import annotations

from urllib.parse import quote

import pytest
from conftest import KEY, Clock
from test_first_use_workflow import _api
from test_memory import MemoryWorld, erase_approved
from test_operations_api import OpsWorld
from test_pending_approvals import _request as approval_request

from atlas_core import approval_queue, goals, memory
from atlas_core.actions import ActionGateway
from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.memory import MemoryStore


def _walk(fetch, *, pages_expected: int | None = None) -> list[str]:
    """Follow next_cursor from the first page to the end; return every listed id once, in order. `fetch(cursor)` returns one page."""
    seen, cursor, pages = [], None, 0
    while True:
        page = fetch(cursor)
        pages += 1
        assert pages < 50, "the cursor never ends"
        if page["truncated"]:
            assert page.get("next_cursor"), "a truncated page must name where to resume"
        else:
            assert "next_cursor" not in page, "the last page names no cursor"
            break
        cursor = page["next_cursor"]
        seen.extend(page["_ids"])
    seen.extend(page["_ids"])
    assert pages_expected is None or pages == pages_expected
    return seen


def test_the_deletion_audit_store_pages_through_every_entry_and_refuses_a_malformed_cursor(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MAX_LISTED", 2)
    store = MemoryStore(tmp_path / "memory.db", KEY, Clock())
    try:
        made = [store.remember(f"synthetic fact number {n}")["memory_id"] for n in range(5)]
        for memory_id in made:
            store.delete([memory_id])

        def fetch(cursor):
            page = store.deletions() if cursor is None else store.deletions(cursor)
            return {**page, "_ids": [row["memory_id"] for row in page["items"]]}

        assert _walk(fetch, pages_expected=3) == list(reversed(made))  # newest first, nothing lost or repeated
        with pytest.raises(CoreError) as refused:
            store.deletions("not a cursor!")
        assert refused.value.code == "invalid_request"
    finally:
        store.close()


def test_the_owner_reads_the_deletion_audit_past_the_cap_over_the_signed_api(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MAX_LISTED", 2)
    world = MemoryWorld(tmp_path)
    try:
        call = _api(world, world.build())
        made = [call("POST", "/v1/memory/remember", {"text": f"synthetic note {n}"}, status=201)["memory_id"] for n in range(5)]
        for memory_id in made:
            erase_approved(call, {"memory_ids": [memory_id]})

        def fetch(cursor):
            route = "/v1/memory/deletions" + ("" if cursor is None else f"?cursor={quote(cursor)}")
            page = call("GET", route)
            validate("MemoryDeletionList", page, "1.1")
            return {**page, "_ids": [row["memory_id"] for row in page["items"]]}

        assert _walk(fetch, pages_expected=3) == list(reversed(made))
        assert call("GET", "/v1/memory/deletions?cursor=bad%20cursor", status=400)["code"] == "invalid_request"
        assert call("GET", "/v1/memory/deletions?cursor=1&limit=5", status=400)["code"] == "invalid_request"
    finally:
        world.close()


def test_the_pending_approval_list_pages_and_a_vanished_cursor_is_a_conflict(tmp_path, monkeypatch):
    monkeypatch.setattr(approval_queue, "_VISIBLE", 2)
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        drafts = {approval_request(call, f"paging-draft-{n}")["approval_id"] for n in range(5)}

        def fetch(cursor):
            route = "/v1/actions/pending" + ("" if cursor is None else f"?cursor={quote(cursor)}")
            page = call("GET", route)
            validate("PendingApprovalList", page, "1.1")
            return {**page, "_ids": [row["approval_id"] for row in page["items"]]}

        listed = _walk(fetch, pages_expected=3)
        assert sorted(listed) == sorted(drafts) and len(listed) == 5
        first = call("GET", "/v1/actions/pending")
        assert call("GET", "/v1/actions/pending?cursor=ap-no-such-draft", status=409)["code"] == "conflict"
        assert first["next_cursor"] == listed[1]
    finally:
        world.close()


def test_the_approval_decisions_search_pages_with_a_cursor_in_the_body(tmp_path, monkeypatch):
    monkeypatch.setitem(ActionGateway.approval_history.__kwdefaults__, "limit", 2)
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        made = [approval_request(call, f"history-draft-{n}")["approval_id"] for n in range(5)]

        def fetch(cursor):
            body = {"query": ""} if cursor is None else {"query": "", "cursor": cursor}
            page = call("POST", "/v1/actions/decisions", body)
            validate("ApprovalHistoryPage", page, "1.1")
            return {**page, "_ids": [row["approval_id"] for row in page["items"]]}

        assert _walk(fetch, pages_expected=3) == list(reversed(made))
        assert call("POST", "/v1/actions/decisions", {"query": "", "cursor": "x" * 201}, status=400)["code"] == "invalid_request"
    finally:
        world.close()


def test_the_goal_list_pages_through_every_goal_with_a_cursor(tmp_path, monkeypatch):
    monkeypatch.setattr(goals, "MAX_GOALS", 2)
    monkeypatch.setattr(goals.GoalBook, "_focus", lambda self, *_args: None)  # the focus question needs a local model; these tests cover paging
    world = MemoryWorld(tmp_path)
    try:
        call = _api(world, world.build())
        made = [
            call("POST", "/v1/goals/save", {"text": f"synthetic goal {n}", "priority": "medium", "milestones": []}, status=201)["goal_id"] for n in range(5)
        ]

        def fetch(cursor):
            route = "/v1/goals" + ("" if cursor is None else f"?cursor={quote(cursor)}")
            page = call("GET", route)
            validate("GoalList", page, "1.1")
            return {**page, "_ids": [row["goal_id"] for row in page["goals"]]}

        listed = _walk(fetch, pages_expected=3)
        assert sorted(listed) == sorted(made) and len(listed) == 5
        assert call("GET", "/v1/goals?cursor=gl-no-such-goal", status=409)["code"] == "conflict"
        assert call("GET", "/v1/goals?limit=2", status=400)["code"] == "invalid_request"
    finally:
        world.close()
