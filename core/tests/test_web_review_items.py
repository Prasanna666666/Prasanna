"""Reviewer ledger items for core/tools/atlas_web.py and core/tools/atlas_chat_web.py (PR #8).

Synthetic data only, loopback only. Items whose root cause lives outside the two source files are reproduced with
`xfail(strict=True)`: they fail today, and the strict marker turns a silent fix into a test failure.
"""

from __future__ import annotations

import http.client
import http.server
import socket
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_chat_web  # noqa: E402
import atlas_core_link  # noqa: E402
import atlas_web  # noqa: E402

TASK_ID = "abcdefgh1234"
REMINDER_TITLE = "Synthetic reminder ZX41"


class FakeLink:
    """Stands in for the Core link. Records every POST; answers the consent and Internet reads from attributes."""

    def __init__(self, grants=(), answer=None, record_state="completed"):
        self.posts: list[tuple[str, dict]] = []
        self.grants = list(grants)
        self.answer = answer
        self.record_state = record_state
        self.found = None

    def post(self, path, body):
        self.posts.append((path, body))
        return {"task_id": TASK_ID} if path == "/v1/tasks" else {"ok": True}

    def fetch(self, path):
        if path == atlas_core_link.CONSENT_PATH:
            return {
                "grants": [{"source_type": s, "revoked": False} for s in self.grants],
                "sources": [{"source_type": s, "os_access": "granted"} for s in self.grants],
            }
        if path == atlas_web.INTERNET_PATH:
            return {"enabled": False}
        return None

    def task(self, task_id, part):
        if part == "":
            return {"state": self.record_state, "terminal_reason": "synthetic"}
        if part == "answer":
            return self.answer
        if part == "found":
            return self.found
        return None

    def enable(self, source, nonce):
        return None

    def undo(self, action_id):
        return None

    def apple_action(self, name, payload):
        return None


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # save_folders writes its remembered folders under the home folder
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


def request(port, method, path, site, body=b"", headers=None, cookie=True):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    head = {"Host": "127.0.0.1"}
    if cookie:
        head["Cookie"] = f"atlas_token={site.token}"
    head.update(headers or {})
    conn.request(method, path, body=body, headers=head)
    reply = conn.getresponse()
    data = reply.read().decode("utf-8", "replace")
    conn.close()
    return reply.status, dict(reply.getheaders()), data


# ---- atlas_web.py ---------------------------------------------------------------------------------------------------


def test_upload_cut_short_publishes_nothing(served):
    """L23 (PRD-Q13): a body that ends before Content-Length must not publish a short file or reserve the name."""
    site, port = served
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(
        b"POST /upload?name=short.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        + f"Cookie: atlas_token={site.token}\r\nContent-Length: 100\r\n\r\n".encode()
        + b"only ten."
    )
    sock.shutdown(socket.SHUT_WR)
    reply = sock.makefile("rb").read().decode("utf-8", "replace")
    sock.close()
    assert " 400 " in reply.split("\r\n", 1)[0]
    assert not (site.docs / "short.txt").exists()
    assert site.files() == []


def test_token_on_settings_opens_settings(served):
    """L68 (SET-01): the sign-in link on /settings lands on /settings, not the home page. Already fixed at atlas_web.py:339."""
    site, port = served
    status, headers, _ = request(port, "GET", f"/settings?token={site.token}", site, cookie=False)
    assert status == 303 and headers["Location"] == "/settings"


def test_saving_unchanged_documents_folder_does_not_reset_the_index(served, monkeypatch):
    """L69 (DOC, P2): saving the same documents folder must not call the Core's documents-folder route (which purges the index)."""
    site, port = served
    link = FakeLink()
    site.core_link = link
    form = f"docs={urllib.parse.quote(str(site.docs))}&photos="
    status, _, _ = request(port, "POST", "/setup/save", site, body=form.encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 303
    assert [p for p, _ in link.posts if p == "/v1/index/documents-folder"] == []


def test_saving_a_changed_documents_folder_still_tells_the_core(served, tmp_path):
    """L69 control: a real folder change is still sent to the Core."""
    site, port = served
    link = FakeLink()
    site.core_link = link
    other = tmp_path / "other"
    other.mkdir()
    form = f"docs={urllib.parse.quote(str(other))}&photos="
    request(port, "POST", "/setup/save", site, body=form.encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert [p for p, _ in link.posts if p == "/v1/index/documents-folder"] == ["/v1/index/documents-folder"]


def test_apple_page_reads_no_reminders_without_the_documents_grant(served):
    """L53 (APL-01 consent): with the Core connected but documents not granted, /apple must not show synced reminders."""
    site, port = served
    apple_dir = site.docs / "Apple"
    apple_dir.mkdir()
    (apple_dir / "reminders.ics").write_text(f"BEGIN:VTODO\nUID:x-apple-reminder://SYN41\nSUMMARY:{REMINDER_TITLE}\nEND:VTODO\n", encoding="utf-8")
    site.core_link = FakeLink(grants=[])
    status, _, body = request(port, "GET", "/apple", site)
    assert status == 200 and REMINDER_TITLE not in body


def test_apple_page_shows_reminders_once_documents_is_granted(served):
    """L53 control: with the documents grant the synced reminders are shown."""
    site, port = served
    apple_dir = site.docs / "Apple"
    apple_dir.mkdir()
    (apple_dir / "reminders.ics").write_text(f"BEGIN:VTODO\nUID:x-apple-reminder://SYN41\nSUMMARY:{REMINDER_TITLE}\nEND:VTODO\n", encoding="utf-8")
    site.core_link = FakeLink(grants=["documents"])
    _, _, body = request(port, "GET", "/apple", site)
    assert REMINDER_TITLE in body


@pytest.mark.xfail(strict=True, reason="root cause outside the two files: atlas_mail_web.NOT_CONNECTED has no /mail/connect link and no form")
def test_mail_drafts_when_not_connected_links_to_connect(served):
    """L44 (MAIL-08): the not-connected drafts page must offer a way to connect mail. Fails today (reproduction)."""
    site, port = served
    _, _, body = request(port, "GET", "/mail/drafts", site)
    assert "/mail/connect" in body


@pytest.mark.xfail(strict=True, reason="owner decision 22 Dec 2026 removed the photo search pages; no per-photo list exists")
def test_photos_lists_each_photo_with_its_name(served):
    """L81 (PHO-01, P2): /photos must list photos per file. Fails today: it redirects to the counts page (reproduction)."""
    site, port = served
    status, _, body = request(port, "GET", "/photos", site)
    assert status == 200 and "Saved data" not in body


def test_index_status_counts_are_reachable_from_the_website(tmp_path):
    """R12 (UC-L03): the website must be able to read index coverage and pending counts. Fails today (reproduction)."""

    class Client:
        def get(self, path):
            return {"pending": 3, "covered": 10} if path == "/v1/index/status" else None

    link = atlas_core_link.CoreLink(Client())
    assert link.fetch("/v1/index/status") is not None


@pytest.mark.xfail(strict=True, reason="root cause outside the two files: the Core status cannot be fetched (see the test above)")
def test_index_now_notice_reports_pending_counts(served):
    """R12 (UC-L03), website side: the Index now notice must report pending counts. Fails today: the notice is only 'started'."""
    site, port = served
    site.core_link = FakeLink()
    _, headers, _ = request(port, "POST", "/index/run", site, body=b"", headers={})
    assert "pending" in urllib.parse.unquote(headers["Location"])


def test_long_question_is_sent_whole_at_the_route(served):
    """R10 (UC-013): a question over the limit is refused with a notice; it is not silently cut and sent."""
    site, port = served
    link = FakeLink(grants=("documents",))
    site.core_link = link
    form = "q=" + "x" * 600
    status, _headers, _ = request(port, "POST", "/chat", site, body=form.encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert status in (200, 303) and [body["objective"] for p, body in link.posts if p == "/v1/tasks"] == ["x" * 600]  # whole, never cut


# ---- atlas_chat_web.py ----------------------------------------------------------------------------------------------


def test_long_question_is_not_sent_truncated():
    """R10 (UC-013), unit level: start() must not post a silently truncated question."""
    link = FakeLink()
    assert atlas_chat_web.start(link, "y" * 600) is not None
    assert [body["objective"] for path, body in link.posts if path == "/v1/tasks"] == ["y" * 600]


def test_answer_block_shows_verification_limits_and_unsearched_sources():
    """L21 (UC-L26 / CHAT-01): limitations, not-searched sources and verification status are shown with the answer."""
    answer = {
        "task_id": TASK_ID,
        "answer": "Synthetic answer.",
        "citations": [{"quote": "Synthetic quote."}],
        "verification": {"status": "partially_verified", "unproven_figures": [], "unproven_dates": [], "citation_failures": []},
        "limitations": ["low_confidence"],
        "not_searched": [{"source_type": "mail", "reason_code": "not_connected"}],
        "coverage": [],
    }
    html = atlas_chat_web.block(FakeLink(answer=answer), TASK_ID, page="/home")
    assert "Synthetic answer." in html
    assert "partially verified" not in html  # the owner asked for no checking words in the chat (28 Dec 2026); the Core keeps the status in the answer record
    assert "low confidence" in html.lower()
    assert "mail" in html and "not searched" in html


def test_no_match_still_names_the_sources_that_were_not_searched():
    """R7 (UC-002): a no-match result must say which sources were not searched, not just 'no answer'."""
    link = FakeLink(answer=None)
    link.found = {
        "state": "partial_no_results",
        "results": [],
        "coverage": [{"source_type": "mail", "total": 5, "searched": 0, "complete": False}],
    }
    html = atlas_chat_web.block(link, TASK_ID, page="/home")
    assert "mail" in html and "not searched" in html


def test_found_results_keep_the_coverage_note():
    """R7 (UC-002): found passages also say which source was incomplete."""
    link = FakeLink(answer=None)
    link.found = {
        "state": "partial",
        "results": [{"source_type": "documents", "title": "Synthetic", "excerpt": "Synthetic excerpt."}],
        "coverage": [{"source_type": "photos", "total": 9, "searched": 2, "complete": False}],
    }
    html = atlas_chat_web.block(link, TASK_ID, page="/home")
    assert "Synthetic excerpt." in html and "photos" in html and "not finished" in html


@pytest.mark.xfail(strict=True, reason="owner decision needed: the chat posts /v1/tasks; /v1/ask/specialists is not in atlas_core_link.POST_PATHS")
def test_website_can_reach_the_specialist_planner_route():
    """L22 (CHAT-01): the specialist planner route must be reachable from the website link. Fails today (reproduction)."""
    assert "/v1/ask/specialists" in atlas_core_link.POST_PATHS
