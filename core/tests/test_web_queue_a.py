"""Reviewer queue A (PR #8 comment 7990267620), website side. Synthetic data only, loopback only.

Each test reproduces one finding: UC-039/UC-L04, PHO-03, DOC-04, PRD-Q12, PRD-Q09/PRD-Q13 and UC-016.
"""

from __future__ import annotations

import http.client
import http.server
import sys
import threading
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_chat_web  # noqa: E402
import atlas_home_web  # noqa: E402
import atlas_timeline_web  # noqa: E402
import atlas_web  # noqa: E402

FILE_ID = "d" + "0" * 24


class QueueLink:
    """A Core link stand-in: `fetch` answers from a dict keyed by path; `task` answers the chat record and its parts."""

    def __init__(self, fetched=None, record=None, parts=None):
        self.fetched = fetched or {}
        self.record = record
        self.parts = parts or {}

    def fetch(self, path):
        return self.fetched.get(path)

    def post(self, path, body):
        return {"ok": True}

    def task(self, task_id, part):
        return self.record if part == "" else self.parts.get(part)

    def enable(self, source, nonce):
        return None

    def undo(self, action_id):
        return None

    def apple_action(self, name, payload):
        return None


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    docs = tmp_path / "docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield site, server.server_address[1]
    server.shutdown()
    server.server_close()


def get(port, path, site):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path, headers={"Host": "127.0.0.1", "Cookie": f"atlas_token={site.token}"})
    reply = conn.getresponse()
    body = reply.read().decode("utf-8", "replace")
    conn.close()
    return reply.status, body


# ---- 1. UC-039 / UC-L04: unreadable files with their reason, and index progress --------------------------------------


def test_home_shows_index_progress_and_the_reason_for_each_unreadable_file(served):
    """The website shows the index progress and each unreadable file's reason (unsupported_format), not only the signed endpoint."""
    site, port = served
    site.core_link = QueueLink(
        fetched={
            "/v1/index/status": {"state": "building", "indexed": 3, "total": 10, "failed": [{"reason_code": "unsupported_format", "count": 2}]},
            "/v1/index/unreadable": {
                "files": [
                    {"file_id": FILE_ID, "format": "other", "reason_code": "unsupported_format", "size_bytes": 12, "modified": None, "source_type": "documents"}
                ],
                "truncated": False,
            },
        }
    )
    status, body = get(port, "/settings", site)
    assert status == 200
    assert "3 of 10" in body and "building" in body
    assert "Unsupported format" in body and "unsupported_format" in body


def test_unreadable_panel_is_empty_without_a_core_answer():
    assert atlas_web.index_panel(None, None) == ""


# ---- 2. PHO-03: visible link to the timeline, and a notice beyond the months shown --------------------------------------


def test_photos_index_links_to_the_timeline(served):
    site, port = served
    _, body = get(port, "/photos/index", site)
    assert "href='/photos/timeline'" in body


def test_timeline_says_when_older_months_are_not_listed():
    months = [{"month": f"{2000 + i // 12}-{i % 12 + 1:02d}", "photos": 1, "videos": 0} for i in range(atlas_timeline_web.MONTHS_SHOWN)]
    body = atlas_timeline_web.timeline_page({"state": "metadata_snapshot", "months": months, "latest": [], "total_in_snapshot": 36}).decode()
    assert "newest 36 months" in body and "Older months are not listed" in body


def test_timeline_has_no_older_months_notice_below_the_limit():
    body = atlas_timeline_web.timeline_page({"state": "metadata_snapshot", "months": [{"month": "2026-01", "photos": 1, "videos": 0}], "latest": []}).decode()
    assert "Older months" not in body


# ---- 3. DOC-04: page locator shown with each passage --------------------------------------------------------------------


def test_answer_citation_shows_its_page_locator():
    answer = {
        "answer": "The boiler repair cost 120.",
        "citations": [{"quote": "Boiler repair 120", "evidence": {"source_id": "s1", "locator": {"kind": "page", "page": 3}}}],
        "verification": {"status": "verified"},
        "limitations": [],
    }
    body = atlas_chat_web.block(QueueLink(record={"state": "completed"}, parts={"answer": answer}), "task-abc12345", page="/home")
    assert "page 3" in body


def test_found_passage_shows_its_page_locator():
    found = {
        "state": "results",
        "results": [
            {
                "source_type": "documents",
                "title": "Boiler notes",
                "excerpt": "Boiler repair 120",
                "locator_kind": "page",
                "locator": {"kind": "page", "page": 7},
            }
        ],
        "coverage": [],
    }
    body = atlas_chat_web.block(QueueLink(record={"state": "completed"}, parts={"found": found}), "task-abc12345", page="/home")
    assert "page 7" in body


# ---- 4. PRD-Q12: a plain scan error, no backend diagnostic or path ------------------------------------------------------


def test_photo_scan_error_shows_plain_text_without_the_diagnostic_or_path(served):
    site, port = served
    site.scan.update(status="failed", error="OSError: [Errno 13] /Users/owner/Pictures/private/IMG_0001.jpg")
    _, body = get(port, "/photos/index", site)
    assert "The scan stopped with an error" in body
    assert "/Users/owner" not in body and "OSError" not in body and "Errno" not in body and "IMG_0001" not in body


# ---- 5. PRD-Q09 / PRD-Q13: the ranked-shortlist cap and truncated excerpts are stated ------------------------------------


def test_found_fallback_states_the_shortlist_cap_and_truncated_excerpts():
    results = [
        {"source_type": "documents", "title": f"Note {n}", "excerpt": "x" * 300, "locator_kind": "page", "locator": {"kind": "page", "page": 1}}
        for n in range(atlas_chat_web.SHORTLIST_CAP)
    ]
    found = {"state": "results", "results": results, "coverage": []}
    body = atlas_chat_web.block(QueueLink(record={"state": "completed"}, parts={"found": found}), "task-abc12345", page="/home")
    assert f"up to {atlas_chat_web.SHORTLIST_CAP} matching passages" in body and "ranked shortlist" in body
    assert "Excerpts are cut" in body


def test_shortlist_cap_matches_the_core_library_limit():
    from atlas_core.service import LIBRARY_LIMIT

    assert atlas_chat_web.SHORTLIST_CAP == LIBRARY_LIMIT


# ---- 6. UC-016: the canonical outcome and next step are shown -----------------------------------------------------------


def test_partial_outcome_shows_outcome_and_next_step():
    found = {"state": "partial", "results": [], "coverage": []}
    record = {"state": "partially_completed", "terminal_reason": "synthetic"}
    body = atlas_chat_web.block(QueueLink(record=record, parts={"found": found}), "task-abc12345", page="/home")
    assert "Outcome: partial" in body
    assert atlas_chat_web.NEXT_STEP_TEXT["read_remaining_sources"] in body


def test_blocked_outcome_shows_outcome_and_next_step():
    record = {"state": "failed", "terminal_reason": "source_denied"}
    body = atlas_chat_web.block(QueueLink(record=record), "task-abc12345", page="/home")
    assert "Outcome: blocked" in body and atlas_chat_web.NEXT_STEP_TEXT["regrant_source"] in body


def test_home_page_renders_the_outcome_block_from_the_core_record():
    """The Core's 1.1 record carries outcome and next_step; the Home renderer uses those fields as they are."""
    record = {"state": "completed", "terminal_reason": None, "outcome": "completed", "next_step": "none"}
    body = atlas_chat_web.block(
        QueueLink(record=record, parts={"answer": {"answer": "Done.", "citations": [], "verification": {}, "limitations": []}}), "task-abc12345", page="/home"
    )
    assert "Outcome: completed" in body and atlas_chat_web.NEXT_STEP_TEXT["none"] in body
    assert atlas_home_web.home_page(type("S", (), {"core_link": None})(), core_html=body)
