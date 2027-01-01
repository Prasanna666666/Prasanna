"""MAIL-05 / MAIL-06 / MAIL-12: the website's Mail screen over a scripted Core link. Synthetic mail only."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_mail_web as mail_web

DRAFT = {"draft_id": "mail-1", "to": ["a@example.com"], "cc": [], "bcc": [], "subject": "Hello <b>", "body": "Yes.", "updated": "2027-01-01T10:00:00+00:00"}
HELD = {"id": "2", "from": "x@example.com", "subject": "Prize", "date": "2027-01-01", "held": "Blocked: malware", "needs": "pay", "attachments": []}


class Link:
    def __init__(self, can_send: bool = True) -> None:
        self.can_send, self.calls = can_send, []

    def post(self, path, body):
        self.calls.append((path, body))
        if path == "/v1/mail/list":
            return {"status": "ready", "scanner": "running", "synced": 1, "total": 1, "messages": [HELD]}
        if path == "/v1/mail/open":
            return HELD | {"text": "SECRET-TEXT", "attachments": [{"part": "1", "name": "a.exe", "size": 10}]}
        if path == "/v1/mail/attachment":
            return {"name": '../a";\n.pdf', "mime": "application/pdf", "data_base64": base64.b64encode(b"%PDF").decode()}
        if path.startswith("/v1/mail/drafts"):
            return dict(DRAFT)
        return {"status": "approved"}

    def fetch(self, _path):
        return {"drafts": [], "can_send": self.can_send}

    def mail_send(self, payload, key, approval_id=""):
        self.calls.append(("send", payload, key, approval_id))
        if approval_id:
            return {"status": "done"}
        return {"status": "needs_approval", "approval_id": "ap-1", "exact_payload": payload}


def _page(link, **query):
    return mail_web.page(link, {k: [v] for k, v in query.items()}).decode()


def test_a_held_mail_shows_sender_and_subject_and_nothing_else():
    listed, opened = _page(Link()), _page(Link(), id="2")
    assert "Blocked: malware" in listed and "Needs you" not in listed
    assert "Blocked: malware" in opened and "SECRET-TEXT" not in opened and "a.exe" not in opened and "Reply" not in opened


def test_a_download_name_cannot_carry_a_path_or_a_header():
    data, name = mail_web.attachment(Link(), {"id": ["2"], "part": ["1"]})
    assert data == b"%PDF" and "/" not in name and '"' not in name and "\n" not in name and "%0A" not in name


def test_writing_and_saving_send_nothing():
    link = Link()
    form = {"draft_id": "mail-1", "to": "a@example.com; b@example.com", "subject": "Hello", "body": "x\r\ny", "do": "save"}
    body, location = mail_web.post(link, mail_web.SAVE_POST, form)
    assert b"Draft saved." in body and not location and not [c for c in link.calls if c[0] == "send"]
    assert link.calls[-1][1]["to"] == ["a@example.com", "b@example.com"] and link.calls[-1][1]["body"] == "x\ny"


def test_review_shows_the_exact_message_and_only_send_now_approves_it():
    link = Link()
    shown = mail_web.post(link, mail_web.SAVE_POST, {"draft_id": "mail-1", "to": "a@example.com", "do": "review"})[0].decode()
    assert "Send this message?" in shown and "Hello &lt;b&gt;" in shown and "name='approval_id' value='ap-1'" in shown
    assert not [c for c in link.calls if c[0] == "/v1/actions/approve"]
    asked = next(c for c in link.calls if c[0] == "send")
    assert "updated" not in asked[1]
    _, location = mail_web.post(link, mail_web.SEND_POST, {"draft_id": "mail-1", "approval_id": "ap-1", "key": asked[2]})
    assert location == "/mail?notice=Sent." and ("/v1/actions/approve", {"approval_id": "ap-1"}) in link.calls
    assert link.calls[-1] == ("send", asked[1], asked[2], "ap-1")


def test_a_read_only_connection_keeps_the_draft_and_asks_for_no_approval():
    link = Link(can_send=False)
    shown = mail_web.post(link, mail_web.SAVE_POST, {"draft_id": "mail-1", "to": "a@example.com", "do": "review"})[0].decode()
    assert "reading only" in shown and not [c for c in link.calls if c[0] == "send"]
