"""The mail pages of the local website, over real HTTP on 127.0.0.1. SYNTHETIC mail, a fake sender (never Apple Mail),
a test key, and a temporary documents folder."""

from __future__ import annotations

import http.server
import os
import re
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_mail_web as mail_web  # noqa: E402
import atlas_web  # noqa: E402

from atlas_core import mail_compose, mail_search  # noqa: E402
from atlas_core.actions import ActionGateway  # noqa: E402
from tests.test_mail_search import message  # noqa: E402  (the synthetic message builder)

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a system proxy


@pytest.fixture
def site(tmp_path):
    key = os.urandom(32)
    s = atlas_web.Site(tmp_path / "docs", save_topics=False)
    sent: list[tuple] = []
    gateway = ActionGateway()
    mail_compose.register_send(gateway, lambda to, subject, body: sent.append((to, subject, body)) or {"done": True})
    msgs = [
        message(
            "m1",
            "alice@example.invalid",
            "2026-03-01T09:00:00Z",
            "Quarterly plan",
            "Let us meet about the budget.",
            [("plan.txt", "text/plain", b"Budget line: travel allowance 4200")],
        ),
        message("m2", "eve@example.invalid", "2026-04-02T09:00:00Z", "<script>alert(1)</script>", "Hostile subject, alert words."),
    ]
    s.mail = mail_web.MailSite(
        messages=lambda: list(msgs),
        index=mail_search.AttachmentIndex(tmp_path / "idx", key),
        drafts=mail_compose.DraftStore(tmp_path / "drafts", key),
        gateway=gateway,
    )
    s.sent = sent
    atlas_web.Handler.site = s
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s.base = f"http://127.0.0.1:{server.server_address[1]}"
    yield s
    server.shutdown()
    server.server_close()


def call(s, path, data=None, cookie=True):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(s.base + path, data=body)
    if cookie:
        request.add_header("Cookie", f"atlas_token={s.token}")
    try:
        with OPENER.open(request, timeout=10) as reply:
            return reply.status, reply.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def test_without_a_sign_in_the_mail_pages_are_refused(site):
    assert call(site, "/mail", cookie=False)[0] == 403
    assert call(site, "/mail/drafts", cookie=False)[0] == 403


def test_without_a_mail_source_the_pages_say_so(site):
    site.mail = None
    status, page = call(site, "/mail?q=budget")
    assert status == 200 and "Mail is not connected on this computer" in page


def test_search_finds_messages_and_attachment_text_and_escapes_subjects(site):
    status, page = call(site, "/mail?q=allowance&attachments=1")
    assert status == 200 and "Quarterly plan" in page and "1 match" in page
    status, page = call(site, "/mail?q=alert")
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


def test_bad_query_is_shown_as_a_refusal(site):
    status, page = call(site, "/mail?q=-onlyexcluded")
    assert status == 200 and "Search not run" in page


def test_draft_review_and_approval_send_exactly_once(site):
    status, page = call(site, "/mail/draft", {"id": "", "to": "dana@example.invalid", "subject": "Meeting", "body": "Tuesday at 10?"})
    assert "Draft saved." in page
    draft_id = re.search(r"Review and send (d[0-9a-f]+)", call(site, "/mail/drafts")[1]).group(1)
    assert site.sent == []  # saving sends nothing

    status, review = call(site, "/mail/propose", {"draft": draft_id})
    assert status == 200 and "Nothing has been sent" in review and "Tuesday at 10?" in review
    assert site.sent == []  # review sends nothing
    approval = re.search(r"name='approval' value='([^']+)'", review).group(1)

    status, page = call(site, "/mail/approve", {"approval": approval})
    assert "Sent." in page
    assert site.sent == [(["dana@example.invalid"], "Meeting", "Tuesday at 10?")]

    status, page = call(site, "/mail/approve", {"approval": approval})
    assert "not waiting" in page
    assert len(site.sent) == 1  # an approval works once


def test_a_bad_recipient_is_refused_before_anything_is_kept(site):
    _, page = call(site, "/mail/draft", {"id": "", "to": "not-an-address", "subject": "x", "body": "y"})
    assert "Draft not saved" in page
    assert call(site, "/mail/drafts")[1].count("Review and send") == 0
