"""PR #8 reviewer items MAIL-01 to MAIL-06 and UC-047. SYNTHETIC mail only, a fake sender (never Apple Mail), a test key."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_mail_web as mail_web  # noqa: E402

from atlas_core import mail_compose, mail_search  # noqa: E402
from atlas_core.actions import ActionGateway  # noqa: E402
from tests.test_mail import INVOICE, MAIL, box, build, make  # noqa: E402
from tests.test_mail_search import message  # noqa: E402
from tests.test_mail_web import call, site  # noqa: E402,F401  (the real-HTTP site fixture)


def _site(tmp_path: Path, msgs: list[dict]):
    key = os.urandom(32)
    sent: list[tuple] = []
    gateway = ActionGateway()
    mail_compose.register_send(gateway, lambda to, subject, body: sent.append((to, subject, body)) or {"done": True})
    mail = mail_web.MailSite(
        messages=lambda: list(msgs),
        index=mail_search.AttachmentIndex(tmp_path / "idx", key),
        drafts=mail_compose.DraftStore(tmp_path / "drafts", key),
        gateway=gateway,
    )
    return mail, sent


def _msgs() -> list[dict]:
    return [
        message("a", "amy@example.invalid", "2026-02-01T09:00:00Z", "Status report", "The report is ready."),
        message(
            "z", "zed@example.invalid", "2026-03-01T09:00:00Z", "Budget report", "The report needs a review.", [("notes.txt", "text/plain", b"report notes 77")]
        ),
        message("m", "mia@example.invalid", "2026-04-01T09:00:00Z", "Lunch", "Report on lunch.", [("art.png", "image/png", b"\x89PNG synthetic")]),
    ]


# ---------- MAIL-01: the ordinary /mail route ----------


@pytest.mark.xfail(
    strict=False,
    reason="MAIL-01 open: the fixture injects a MailSite; the real launcher builds none until a mail source is connected (Keychain and Apple Mail are Mac-only here)",
)
def test_mail_route_serves_the_search_page_with_operators(site):  # noqa: F811
    status, body = call(site, "/mail")
    assert status == 200 and "name='q'" in body and "name='sort'" in body


# ---------- MAIL-02: sort and filters in the owner UI ----------


def test_the_order_control_can_give_ascending_results(tmp_path):
    mail, _ = _site(tmp_path, _msgs())
    desc = mail_web.search_page(mail, {"q": ["report"], "sort": ["sender"], "order": ["desc"]}).decode()
    asc = mail_web.search_page(mail, {"q": ["report"], "sort": ["sender"], "order": ["asc"]}).decode()
    assert desc.index("zed@example.invalid") < desc.index("amy@example.invalid")
    assert asc.index("amy@example.invalid") < asc.index("zed@example.invalid")


def test_the_sort_by_subject_and_the_date_range_and_attachment_filter_work(tmp_path):
    mail, _ = _site(tmp_path, _msgs())
    by_subject = mail_web.search_page(mail, {"q": ["report"], "sort": ["subject"], "order": ["asc"]}).decode()
    assert by_subject.index("Budget report") < by_subject.index("Status report")
    ranged = mail_web.search_page(mail, {"q": ["report"], "since": ["2026-02-15"], "until": ["2026-03-15"]}).decode()
    assert "Budget report" in ranged and "Status report" not in ranged and "Lunch" not in ranged
    with_files = mail_web.search_page(mail, {"q": ["report"], "attachments": ["1"]}).decode()
    assert "Budget report" in with_files and "Status report" not in with_files


def test_an_impossible_date_is_refused_not_silently_ignored(tmp_path):
    mail, _ = _site(tmp_path, _msgs())
    page = mail_web.search_page(mail, {"q": ["report"], "since": ["2026-13-45"]}).decode()
    assert "Search not run" in page and "Status report" not in page


# ---------- MAIL-03: attachment search and preview ----------


def test_an_attachment_hit_links_to_a_preview_that_shows_its_text(tmp_path):
    mail, _ = _site(tmp_path, _msgs())
    page = mail_web.search_page(mail, {"q": ["77"]}).decode()
    assert "Budget report" in page and "/mail/attachment?" in page
    preview = mail_web.attachment_preview(mail, "z", "notes.txt").decode()
    assert "report notes 77" in preview


def test_a_preview_reports_an_unsupported_attachment_with_its_reason(tmp_path):
    mail, _ = _site(tmp_path, _msgs())
    preview = mail_web.attachment_preview(mail, "m", "art.png").decode()
    assert "Not searched: format not supported" in preview
    missing = mail_web.attachment_preview(mail, "m", "nope.txt").decode()
    assert "No such attachment" in missing


# ---------- MAIL-04: attachment text kept encrypted and purged ----------


def test_purging_attachment_text_removes_every_index_file(tmp_path):
    mail, _ = _site(tmp_path, _msgs())
    mail_web.search_page(mail, {"q": ["77"]})
    assert list((tmp_path / "idx").glob("*.idx"))
    notice = mail_web.purge_attachment_text(mail)
    assert notice == "Attachment text removed: 3 file(s)."  # every message with bytes was indexed by the search
    assert list((tmp_path / "idx").glob("*.idx")) == []


def test_the_attachment_index_refuses_a_missing_key(tmp_path):
    with pytest.raises(mail_search.MailSearchError) as caught:
        mail_search.AttachmentIndex(tmp_path / "idx", b"short")
    assert caught.value.code == "keychain_unavailable"


# ---------- MAIL-05: owner draft lifecycle ----------


def test_the_drafts_list_shows_subject_and_each_draft_can_be_opened_and_deleted(tmp_path):
    mail, sent = _site(tmp_path, _msgs())
    mail_web.save_draft(mail, {"id": "d-trip", "to": "amy@example.invalid", "subject": "Trip plan", "body": "Dates attached."})
    listing = mail_web.drafts_page(mail).decode()
    assert "Trip plan" in listing and "/mail/drafts?id=d-trip" in listing
    assert mail_web.delete_draft(mail, "d-trip") == "Draft deleted."
    assert mail.drafts.load("d-trip") is None and "d-trip" not in mail.drafts.ids()
    assert sent == []


def test_a_saved_draft_is_encrypted_at_rest_and_nothing_is_sent(tmp_path):
    mail, sent = _site(tmp_path, _msgs())
    mail_web.save_draft(mail, {"id": "d-secret", "to": "amy@example.invalid", "subject": "SUBJ-PLAIN-4411", "body": "BODY-PLAIN-9902"})
    stored = b"".join(p.read_bytes() for p in (tmp_path / "drafts").iterdir() if p.is_file())
    assert b"SUBJ-PLAIN-4411" not in stored and b"BODY-PLAIN-9902" not in stored
    assert sent == []


# ---------- MAIL-06: an edited draft invalidates its approval ----------


def _draft(mail, draft_id="d-1", subject="Trip plan", body="Dates attached."):
    mail_web.save_draft(mail, {"id": draft_id, "to": "amy@example.invalid", "subject": subject, "body": body})


def _approval_id(page: str) -> str:
    marker = "name='approval' value='"
    return page.split(marker, 1)[1].split("'", 1)[0]


def test_editing_a_draft_makes_the_old_approval_unusable(tmp_path):
    mail, sent = _site(tmp_path, _msgs())
    _draft(mail)
    old = _approval_id(mail_web.propose_page(mail, "d-1").decode())
    _draft(mail, body="Changed: wire the money today.")
    notice = mail_web.approve(mail, old)
    assert sent == [] and notice.startswith(("That approval is not waiting", "Not sent"))


def test_a_draft_changed_in_the_store_cannot_send_the_reviewed_text(tmp_path):
    mail, sent = _site(tmp_path, _msgs())
    _draft(mail)
    old = _approval_id(mail_web.propose_page(mail, "d-1").decode())
    mail.drafts.save("d-1", {"to": ["amy@example.invalid"], "subject": "Trip plan", "body": "Changed without the page."})
    assert mail_web.approve(mail, old).startswith("Not sent")
    assert sent == []


def test_a_new_review_after_an_edit_sends_the_new_text_exactly_once(tmp_path):
    mail, sent = _site(tmp_path, _msgs())
    _draft(mail)
    _approval_id(mail_web.propose_page(mail, "d-1").decode())
    _draft(mail, body="Final text.")
    fresh = _approval_id(mail_web.propose_page(mail, "d-1").decode())
    assert mail_web.approve(mail, fresh) == "Sent."
    assert sent == [(["amy@example.invalid"], "Trip plan", "Final text.")]
    assert mail_web.approve(mail, fresh).startswith("That approval is not waiting")
    assert len(sent) == 1


# ---------- UC-047: own text and quoted text in one paragraph ----------


def test_own_and_quoted_lines_inside_one_paragraph_are_labelled_apart(tmp_path):
    body = "Own sentence before the quote.\n> Quoted sentence inside the block.\nOwn sentence after the quote."
    index, _ = make(tmp_path, box(dict(INVOICE, body=body)))
    build(index)
    found = index.search(MAIL, "sentence")
    before = next(p for p in found if "before the quote" in p["text"])
    quoted = next(p for p in found if "Quoted sentence" in p["text"])
    after = next(p for p in found if "after the quote" in p["text"])
    assert before["text"] == "Own sentence before the quote."
    assert quoted["text"] == "> Quoted sentence inside the block."
    assert after["text"] == "Own sentence after the quote."
    assert "attribution" not in before and "attribution" not in after
    assert quoted["attribution"] == "quoted"
    for p in (before, quoted, after):
        assert p["text"] == p["text"].strip()
