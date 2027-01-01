"""MAIL-05 / MAIL-06 / MAIL-12: the website's Mail screen over a scripted Core link. Synthetic mail only."""

from __future__ import annotations

import base64
import re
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


class Queue(Link):
    """One mail that waits for a reply (already written) and one bill."""

    def __init__(self, body: str = "Saturday suits me.") -> None:
        super().__init__()
        self.draft = DRAFT | {"body": body, "in_reply_to": "<q@example.com>", "subject": "Re: Saturday"}
        self.acted = []

    def post(self, path, body):
        self.calls.append((path, body))
        if path == "/v1/mail/list":
            waiting = [
                {"id": "q", "from": "Sam <sam@example.com>", "subject": "Saturday", "date": "2027-01-01T10:00:00Z", "needs": "reply"},
                {"id": "w", "from": "Water", "subject": "Water bill", "date": "2027-01-01T09:00:00Z", "needs": "pay"},
            ]
            return {"status": "ready", "scanner": "running", "messages": waiting}
        if path == "/v1/mail/open":
            if body["id"] == "q":
                return {"id": "q", "text": "Can you come on <b>Saturday</b>?", "message_id_header": "<q@example.com>", "attachments": []}
            return {"id": "w", "text": "Total due: EUR 12.00 by 5 January.", "message_id_header": "<w@example.com>", "attachments": []}
        if path == "/v1/mail/drafts/open":
            return dict(self.draft)
        return {"status": "approved"}

    def fetch(self, path):
        return {"drafts": [{"draft_id": "mail-1"}], "can_send": True} if path == "/v1/mail/drafts" else None

    def calendar_act(self, name, payload):
        self.acted.append((name, payload))
        return {"status": "done"}


def _form(page: str, action: str) -> dict:
    """The hidden fields of the first form posting to `action`, as a browser would send them."""
    part = page.split(f"action='{action}'>", 1)[1].split("</form>", 1)[0]
    return dict(re.findall(r"name='([a-z_]+)' value='([^']*)'", part))


def test_the_page_is_the_queue_of_prepared_actions_with_no_search_and_no_inbox():
    page = _page(Queue())
    assert "Waiting for you (2)" in page and "Recent emails" in page and "Saturday suits me." in page and ">Approve</button>" in page
    assert "Approve adds, for 5 January 2027" in page and "value='2027-01-05'" in page and "Atlas cannot pay" in page
    assert "type='search'" not in page and page.count("popovertarget='w0'") == 2  # the line that opens the popup, and its Close
    assert set(re.findall(r">([A-Z][^<]{0,30})</(?:button|summary|a)>", page.split("class='pop queue", 1)[1].split("<dialog", 1)[0])) <= {
        "Approve",
        "Edit",
        "Dismiss",
        "Close",
    }
    assert "<b>Saturday</b>" not in page  # mail text is never markup


def test_approve_and_send_sends_exactly_the_words_on_the_card_and_clears_it():
    link = Queue()
    form = _form(_page(link), mail_web.APPROVE_POST)
    assert not [c for c in link.calls if c[0] in ("send", "/v1/actions/approve")]  # looking approves nothing
    _, location = mail_web.post(link, mail_web.APPROVE_POST, form)
    sends = [c for c in link.calls if c[0] == "send"]
    assert location == "/mail?notice=Sent." and len(sends) == 2 and sends[1][1]["body"] == "Saturday suits me." and sends[1][3] == "ap-1"
    assert ("/v1/mail/dismiss", {"id": "q"}) in link.calls


def test_a_reply_that_changed_since_it_was_shown_is_not_sent():
    link = Queue()
    form = _form(_page(link), mail_web.APPROVE_POST)
    link.draft = link.draft | {"body": "Something else entirely."}
    _, location = mail_web.post(link, mail_web.APPROVE_POST, form)
    assert "Nothing+was+sent" in location and not [c for c in link.calls if c[0] == "send"]


def test_a_reply_with_a_decision_left_open_cannot_be_approved():
    page = _page(Queue("I can come: [yes or no]."))
    assert ">Approve</button>" not in page.split("id='w0'", 1)[1].split("id='w1'", 1)[0] and "Fill in what is in brackets first." in page


def test_dismiss_and_the_reminder_button_act_and_clear_the_card():
    link = Queue()
    page = _page(link)
    mail_web.post(link, mail_web.SKIP_POST, _form(page, mail_web.SKIP_POST))
    assert ("/v1/mail/drafts/discard", {"draft_id": "mail-1"}) in link.calls and ("/v1/mail/dismiss", {"id": "q"}) in link.calls
    form = _form(page, mail_web.REMIND_POST) | {"day": "2027-01-05", "zone": "Europe/Berlin"}
    _, location = mail_web.post(link, mail_web.REMIND_POST, form)
    ((name, event),) = link.acted
    assert name == "calendar.create" and event["title"] == "Pay: Water bill" and event["fields"]["starts"].startswith("2027-01-05T09:00")
    assert "Reminder+saved" in location and ("/v1/mail/dismiss", {"id": "w"}) in link.calls


def test_recent_emails_are_lines_that_open_the_message():
    class Rest(Queue):
        def post(self, path, body):
            found = super().post(path, body)
            if path == "/v1/mail/list" and body["view"] == "recent":
                return {"messages": [{"id": "n", "from": "Air", "subject": "Your booking", "date": "2027-01-01", "attachments": [{"part": "1"}]}]}
            return found

    recent = _page(Rest()).split("aria-label='Recent emails'", 1)[1].split("</section>", 1)[0]
    assert "class='row read' href='/mail?id=n'" in recent and "Your booking · files" in recent


def test_every_waiting_action_is_listed_and_a_full_list_says_so():
    class Many(Queue):
        def __init__(self, count: int) -> None:
            super().__init__()
            self.count = count

        def post(self, path, body):
            if path == "/v1/mail/list" and body["view"] == "needs_you":
                return {
                    "scanner": "running",
                    "messages": [{"id": f"m{n}", "from": "A", "subject": f"Bill {n}", "date": "2027-01-01", "needs": "pay"} for n in range(self.count)],
                }
            if path == "/v1/mail/open":
                return {"id": body["id"], "text": "", "message_id_header": body["id"], "attachments": []}
            return super().post(path, body)

        def fetch(self, path):
            return {"drafts": [], "can_send": True}

    some, full = _page(Many(30)), _page(Many(mail_web._MOST_CARDS))
    assert some.count("class='pop queue") == 30 and "Waiting for you (30)" in some and "<div class='figure'>30</div>" in some
    assert "The newest 50 waiting are shown." in full


def test_with_nothing_waiting_the_page_says_so_once_and_the_mail_takes_the_width():
    class Quiet(Queue):
        def post(self, path, body):
            if path == "/v1/mail/list":
                return {
                    "scanner": "running",
                    "messages": [] if body["view"] == "needs_you" else [{"id": "n", "from": "Air", "subject": "Booking", "date": "2027-01-01"}],
                }
            return super().post(path, body)

        def fetch(self, path):
            return {"drafts": [], "can_send": True}

    page = _page(Quiet())
    assert "All clear" in page and "plan-card mail w12" in page and "aria-label='Waiting for you" not in page


def test_the_draft_editor_saves_as_the_owner_types():
    page = mail_web._compose({"draft_id": "d1", "to": [], "subject": "", "body": ""}).decode()
    assert "addEventListener('input'" in page and "b.set('do','save')" in page
