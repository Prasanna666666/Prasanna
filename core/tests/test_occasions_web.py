"""The website's dates page (UC-024): the owner's actions reach the Core as signed calls, the draft list shows no body, and a draft's
body appears only when the owner opens it. Synthetic data only; nothing is sent."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_occasions_web as web

LIST = {
    "today": "2026-11-20",
    "commitments": [
        {"memory_id": "mem-0123456789abcdef", "person": "Sam", "kind": "birthday", "due_on": "2026-12-01", "days_left": 11, "overdue": False, "version": 1}
    ],
    "held": [{"memory_id": "mem-aaaaaaaaaaaaaaaa", "reason": "edited"}],
    "needs_review": 1,
}
DRAFTS = {
    "drafts": [
        {"draft_id": "occasion-0123456789abcdef", "for": "mem-0123456789abcdef", "to": ["sam@example.com"], "subject": "Hi", "status": "draft", "sent": False}
    ]
}


class Core:
    def __init__(self):
        self.calls = []

    def fetch(self, path):
        if path == web.PREFERENCES_PATH:
            return {"preferences": [{"memory_id": "mem-bbbbbbbbbbbbbbbb", "person": "Sam", "text": "Likes short notes"}]}
        return LIST if path == web.LIST_PATH else DRAFTS if path == web.DRAFTS_PATH else None

    def post(self, path, body):
        self.calls.append((path, body))
        if path == web.DRAFT_OPEN_PATH:
            return {
                "draft_id": body["draft_id"],
                "for": "mem-0123456789abcdef",
                "to": ["sam@example.com"],
                "subject": "Hi",
                "body": "SYNTHETIC BODY",
                "status": "draft",
                "sent": False,
            }
        return {"closed": True, "discarded": True}


def test_the_page_shows_commitments_held_records_and_drafts_with_the_actions_the_owner_needs():
    core = Core()
    html = web.page(core.post, core.fetch).decode()
    for needle in (
        "Record a date",
        "Record a preference",
        "Open commitments",
        "Held records",
        "Draft a message",
        "Sam",
        "Reschedule",
        "Remove",
        "Open",
        "Discard",
    ):
        assert needle in html, needle
    assert "SYNTHETIC BODY" not in html  # the body is never in the list
    assert "sam@example.com" in html and "draft, not sent" in html


def test_a_draft_body_appears_only_after_the_owner_opens_that_draft():
    core = Core()
    status, html = web.handle(web.DRAFT_OPEN_PATH, {"draft_id": "occasion-0123456789abcdef"}, core.post, core.fetch)
    assert status == 200 and "SYNTHETIC BODY" in html.decode() and "not sent" in html.decode()
    assert core.calls == [(web.DRAFT_OPEN_PATH, {"draft_id": "occasion-0123456789abcdef"})]


def test_each_form_reaches_its_own_signed_core_route_with_the_fields_it_sent():
    core = Core()
    web.handle(web.RESCHEDULE_PATH, {"memory_id": "mem-0123456789abcdef", "on": "2026-12-05", "expected_version": "1"}, core.post, core.fetch)
    web.handle(web.DRAFT_PATH, {"memory_id": "mem-0123456789abcdef", "to": "sam@example.com", "subject": "Hi", "body": "Text"}, core.post, core.fetch)
    web.handle(web.HELD_DISCARD_PATH, {"memory_id": "mem-aaaaaaaaaaaaaaaa"}, core.post, core.fetch)
    web.handle(web.DATE_PATH, {"person": "Sam", "kind": "Birthday", "on": "2026-12-01", "yearly": "true"}, core.post, core.fetch)
    paths = [p for p, _ in core.calls]
    assert paths == [web.RESCHEDULE_PATH, web.DRAFT_PATH, web.HELD_DISCARD_PATH, web.DATE_PATH]
    assert core.calls[1][1]["to"] == ["sam@example.com"] and core.calls[3][1]["kind"] == "birthday" and core.calls[3][1]["yearly"] is True


def test_an_incomplete_form_is_refused_without_a_core_call():
    core = Core()
    status, html = web.handle(web.DATE_PATH, {"person": "", "kind": "", "on": ""}, core.post, core.fetch)
    assert status == 200 and "not complete" in html.decode()
    assert core.calls == []  # nothing is sent for an incomplete form


def test_without_a_signed_core_the_page_says_so_and_changes_nothing():
    html = web.page(None, None).decode()
    assert "Sign in to the Core" in html and "Nothing is saved" in html
    status, body = web.handle(web.DATE_PATH, {"person": "Sam"}, None, None)
    assert status == 200 and b"Sign in to the Core" in body


def test_a_path_outside_the_page_is_not_found():
    core = Core()
    assert web.handle("/v1/memory/delete", {}, core.post, core.fetch)[0] == 404
    assert core.calls == []


def test_the_page_escapes_owner_text():
    core = Core()
    core.fetch = lambda path: (
        {
            "today": "2026-11-20",
            "commitments": [
                {"memory_id": "mem-0123456789abcdef", "person": "<b>x</b>", "kind": "k", "due_on": "2026-12-01", "days_left": 11, "overdue": False}
            ],
            "held": [],
            "needs_review": 0,
        }
        if path == web.LIST_PATH
        else {"drafts": []}
    )
    html = web.page(core.post, core.fetch).decode()
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def test_the_core_link_allows_exactly_the_occasion_routes_the_page_uses():
    assert web.READ_PATHS <= atlas_core_link.FETCH_PATHS
    assert web.POST_PATHS <= atlas_core_link.POST_PATHS


def test_the_draft_form_picks_a_listed_commitment_and_the_reschedule_form_carries_the_version_read():
    core = Core()
    html = web.page(core.post, core.fetch).decode()
    assert "<select name='memory_id'>" in html and "<option value='mem-0123456789abcdef'>" in html
    assert "name='expected_version' value='1'" in html


def test_a_reschedule_without_the_version_read_is_refused_without_a_core_call():
    core = Core()
    status, _html = web.handle(web.RESCHEDULE_PATH, {"memory_id": "mem-0123456789abcdef", "on": "2026-12-05"}, core.post, core.fetch)
    assert status == 200 and core.calls == []


def test_a_non_number_version_is_refused_without_a_core_call():
    core = Core()
    web.handle(web.RESCHEDULE_PATH, {"memory_id": "mem-0123456789abcdef", "on": "2026-12-05", "expected_version": "one"}, core.post, core.fetch)
    assert core.calls == []


def test_a_disconnected_or_silent_core_is_shown_as_such_not_as_empty_data():
    class Silent(Core):
        def fetch(self, path):
            return None

    html = web.page(Silent().post, Silent().fetch).decode()
    assert "The Core did not answer" in html and "No open commitments" not in html and "Nothing is held back" not in html


def test_a_five_thousand_character_draft_is_kept_not_refused_as_too_large():
    core = Core()
    text = "x" * 5000
    status, html = web.handle(
        web.DRAFT_PATH, {"memory_id": "mem-0123456789abcdef", "to": "sam@example.com", "subject": "Hi", "body": text}, core.post, core.fetch
    )
    assert status == 200 and core.calls[-1][1]["body"] == text and "Draft kept" in html.decode()


def test_a_draft_whose_commitment_is_no_longer_open_says_so():
    class Archived(Core):
        def fetch(self, path):
            if path == web.DRAFTS_PATH:
                return {"drafts": [{**DRAFTS["drafts"][0], "link": "archived"}]}
            return LIST

    assert "no longer open" in web.page(Archived().post, Archived().fetch).decode()


def test_each_held_record_is_identifiable_by_its_id():
    core = Core()
    html = web.page(core.post, core.fetch).decode()
    assert "<code>mem-aaaaaaaaaaaaaaaa</code>" in html


def test_the_owner_edits_an_opened_draft_and_the_edit_reaches_the_core():
    core = Core()
    status, html = web.handle(
        web.DRAFT_EDIT_PATH, {"draft_id": "occasion-0123456789abcdef", "to": "sam@example.com", "subject": "Hi", "body": "EDITED"}, core.post, core.fetch
    )
    assert status == 200 and "Draft saved" in html.decode()
    assert core.calls[-1][0] == web.DRAFT_EDIT_PATH and core.calls[-1][1]["body"] == "EDITED"


def test_a_draft_with_two_recipients_is_edited_as_two_addresses_not_one_string():
    # UC-024 (22 Dec 2026): the website must send each address as its own list entry, as the Core takes them.
    core = Core()
    status, html = web.handle(
        web.DRAFT_EDIT_PATH,
        {"draft_id": "occasion-0123456789abcdef", "to": "one@example.invalid, two@example.invalid", "subject": "Hi", "body": "EDITED"},
        core.post,
        core.fetch,
    )
    assert status == 200 and "Draft saved" in html.decode()
    assert core.calls[-1][1]["to"] == ["one@example.invalid", "two@example.invalid"]


def test_an_empty_recipient_list_is_refused_without_a_core_call():
    core = Core()
    _status, _html = web.handle(
        web.DRAFT_EDIT_PATH, {"draft_id": "occasion-0123456789abcdef", "to": " , ", "subject": "Hi", "body": "x"}, core.post, core.fetch
    )
    assert not any(path == web.DRAFT_EDIT_PATH for path, _ in core.calls)  # nothing is sent when no address is given


def test_preferences_are_listed_with_their_ids():
    core = Core()
    html = web.page(core.post, core.fetch).decode()
    assert "Recorded preferences" in html and "Likes short notes" in html and "mem-bbbbbbbbbbbbbbbb" in html
