"""CON-04, PRD-4-09, PRD-4-11, UC-L12, UC-L13: approvals through the website's own pages and routes, over HTTP and a real Core. SYNTHETIC data,
a recording sender in place of any real transport."""

from __future__ import annotations

import http.server
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_mail_web
import atlas_web
from test_memory import MemoryWorld

from atlas_core import mail_compose, mail_search
from atlas_core.actions import ActionGateway

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
INVITE = {"to": "alex@example.invalid", "event": "synthetic-event", "terms": "synthetic terms"}


class Web:
    """The website on 127.0.0.1, signed in to a started Core."""

    def __init__(self, tmp: Path, **extra) -> None:
        self.world = MemoryWorld(tmp, **extra)
        self.world.build().start()
        self.link = atlas_core_link.CoreLink(self.world.client())
        self.site = atlas_web.Site(self.world.docs, save_topics=False)
        self.site.core_link, self.site.core_fetch, self.site.core_post = self.link, self.link.fetch, self.link.post
        atlas_web.Handler.site = self.site
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, path: str, data: dict[str, str] | None = None) -> str:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_address[1]}{path}", data=body)
        request.add_header("Cookie", f"atlas_token={self.site.token}")
        with OPENER.open(request, timeout=30) as reply:
            return reply.read().decode()

    def propose(self, payload: dict, key: str, action: str = "calendar.send_invitation", approval: str = "") -> dict:
        """What any signed client asks of the Core; a consequential one is held for the owner."""
        body = {"action": action, "payload": payload, "idempotency_key": key, **({"approval_id": approval} if approval else {})}
        return self.link._client.post_json("/v1/actions", body)

    def notice(self, path: str, data: dict[str, str]) -> str:
        return " ".join(re.findall(r"<p (?:class='notice' )?role='status'>([^<]*)</p>", self.call(path, data)))

    def forms(self) -> dict[str, dict[str, str]]:
        """approval id -> the hidden fields of its button on the Actions page."""
        found = re.findall(r"name='approval_id' value='([0-9a-f]{16})'><input type='hidden' name='digest' value='([0-9a-f]{64})'", self.call("/actions"))
        return {approval: {"approval_id": approval, "digest": digest} for approval, digest in found}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.world.close()


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


def test_con_04_each_consequential_action_is_approved_on_the_page_and_runs_once(web):
    send = web.propose(INVITE, "con-04-send")
    erase = web.propose({"id": "synthetic-record"}, "con-04-erase", action="calendar.erase")
    assert (send["code"], erase["code"]) == ("category_1", "category_3")
    forms = web.forms()
    assert set(forms) == {send["approval_id"], erase["approval_id"]} and web.world.sent == [] and web.world.erased == []
    for approval in forms:
        assert "Approved and run once" in web.notice("/actions/approve", forms[approval])
        assert "Nothing was decided or run" in web.notice("/actions/approve", forms[approval])
    assert web.world.sent == [INVITE] and web.world.erased == ["synthetic-record"]


def test_prd_4_09_a_reversible_change_never_prompts_and_a_send_outside_does(web):
    page = web.call("/calendar/create", {"title": "Synthetic dentist", "day": "2026-10-20", "start": "10:00", "end": "11:00", "zone": "Etc/UTC"})
    assert "Event saved for 2026-10-20T10:00:00" in page
    assert web.forms() == {} and "Nothing is waiting for your approval." in web.call("/actions")
    assert "calendar.create" in web.call("/actions")  # it ran: its receipt is listed
    held = web.propose(INVITE, "prd-4-09-send")
    page = web.call("/actions")
    assert list(web.forms()) == [held["approval_id"]] and "Approval category 1" in page and web.world.sent == []


def test_prd_4_11_the_button_is_bound_to_the_exact_draft_shown_and_works_once(web):
    first = web.propose(INVITE, "prd-4-11-a")["approval_id"]
    other = web.propose({**INVITE, "terms": "other synthetic terms"}, "prd-4-11-b")["approval_id"]
    page = web.call("/actions")
    assert all(value in page for value in (*INVITE.values(), "other synthetic terms"))  # the exact preview of both
    forms = web.forms()
    swapped = {"approval_id": first, "digest": forms[other]["digest"]}
    assert "Nothing was decided or run" in web.notice("/actions/approve", swapped) and web.world.sent == []
    assert "Approved and run once" in web.notice("/actions/approve", forms[first])
    assert "Nothing was decided or run" in web.notice("/actions/approve", forms[first])
    assert web.world.sent == [INVITE] and list(web.forms()) == [other]


def test_uc_l12_a_recipient_changed_after_preview_cannot_use_the_previewed_approval(web):
    approval = web.propose(INVITE, "synthetic-uc-l12")["approval_id"]
    previewed = web.forms()[approval]
    assert web.link.post("/v1/actions/approve", {"approval_id": approval})["granted"]  # even once granted
    changed = {**INVITE, "to": "mallory@example.invalid"}
    again = web.propose(changed, "synthetic-uc-l12-changed", approval=approval)
    assert again["status"] == "needs_approval" and again["approval_id"] != approval and web.world.sent == []
    forms = web.forms()
    crossed = {"approval_id": again["approval_id"], "digest": previewed["digest"]}
    assert "Nothing was decided or run" in web.notice("/actions/approve", crossed) and web.world.sent == []
    assert "Approved and run once" in web.notice("/actions/approve", forms[approval])
    assert web.world.sent == [INVITE]  # only what was previewed under that approval; the changed one still waits
    assert list(web.forms()) == [again["approval_id"]]


def test_uc_l13_a_send_has_a_preview_an_approval_receipt_a_key_and_an_outcome_receipt(web):
    approval = web.propose(INVITE, "synthetic-uc-l13")["approval_id"]
    page = web.call("/actions")
    assert all(value in page for value in INVITE.values())
    notice = web.notice("/actions/approve", web.forms()[approval])
    receipt = re.search(r"Receipt ([0-9a-f]{16})", notice).group(1)
    listed = web.call(f"/actions?receipt={receipt}")
    assert receipt in listed and f"approved by you (approval {approval})" in listed and "<td>Done</td>" in listed
    [row] = web.link.receipts_page("", receipt)["receipts"]
    assert row["idempotency_key"] == f"web-approval-{approval}" and row["approval"]["reference"] == approval


def test_uc_l13_a_send_that_failed_after_it_may_have_left_is_reported_as_unknown_not_as_not_run(tmp_path):
    def lost(_payload):
        raise OSError("synthetic lost connection")

    web = Web(tmp_path, outbox=lost)
    try:
        approval = web.propose(INVITE, "synthetic-uc-l13-lost")["approval_id"]
        notice = web.notice("/actions/approve", web.forms()[approval])
        assert "the outcome is unknown" in notice and "did not run" not in notice
        assert "<td>Outcome unknown</td>" in web.call("/actions")
    finally:
        web.close()


def test_uc_l13_a_mail_send_with_an_unknown_outcome_is_never_reported_as_not_sent(tmp_path):
    def lost(_to, _subject, _body):
        raise mail_compose.ComposeError("send_outcome_unknown")

    key = os.urandom(32)
    gateway = ActionGateway()
    mail_compose.register_send(gateway, lost)
    drafts = mail_compose.DraftStore(tmp_path / "drafts", key)
    mail = atlas_mail_web.MailSite(messages=list, index=mail_search.AttachmentIndex(tmp_path / "idx", key), drafts=drafts, gateway=gateway)
    drafts.save("d1", {"to": ["dana@example.invalid"], "subject": "Meeting", "body": "Tuesday?"})
    atlas_mail_web.propose_page(mail, "d1")
    [approval] = mail.proposals
    notice = atlas_mail_web.approve(mail, approval)
    assert "outcome is unknown" in notice and "Not sent" not in notice
    assert "outcome unknown" in atlas_mail_web.propose_page(mail, "d1").decode()  # the same draft is not quietly offered again
