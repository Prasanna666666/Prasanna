"""R13 display fixes on the website (synthetic data only; nothing reaches a real calendar or a real Core).

CAL-01: a calendar create that the Core refuses or fails is shown as not added, with the reason; it is never shown as saved.
UC-024: a one-off commitment close that needs approval is shown as approval required, with a control that continues the
approval flow through the existing approval_id route on the Core.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_calendar_web as calendar_web
import atlas_occasions_web as occasions_web

NOW = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)
ZONE = "Europe/Amsterdam"
SAVED_MARK = "Event saved for"
MEMORY_ID = "mem-0123456789abcdef"
APPROVAL_ID = "apr-synthetic-0001"


def text(body: bytes) -> str:
    return body.decode("utf-8")


# CAL-01: the create form


class CalendarCore:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def fetch(self, path):
        if path.startswith("/v1/calendar"):
            return {"records": [], "offset": 0, "total": 0, "next_cursor": None, "previous_cursor": None}
        return None

    def act(self, name, payload):
        self.calls.append((name, payload))
        return self.answer


def create(core):
    form = {"title": "Dentist", "day": "2026-12-24", "start": "14:00", "end": "15:00", "zone": ZONE}
    return calendar_web.handle("/calendar/create", form, core.fetch, core.act, NOW, new_id=lambda: "cal-test0001")


def test_refused_calendar_create_is_not_shown_as_saved_and_gives_the_reason():
    core = CalendarCore({"status": "refused", "code": "calendar_busy"})
    status, body = create(core)
    page = text(body)
    assert status == 200
    assert SAVED_MARK not in page
    assert "calendar busy" in page
    assert "Not added" in page


def test_failed_calendar_create_is_not_shown_as_saved_and_gives_the_reason():
    core = CalendarCore({"status": "failed", "code": "core_unavailable"})
    _, body = create(core)
    page = text(body)
    assert SAVED_MARK not in page
    assert "core unavailable" in page
    assert "Not added" in page


def test_calendar_create_that_needs_approval_is_not_shown_as_saved():
    core = CalendarCore({"status": "needs_approval", "code": "approval_required", "approval_id": APPROVAL_ID})
    _, body = create(core)
    page = text(body)
    assert SAVED_MARK not in page
    assert "Not added" in page


def test_calendar_create_with_no_answer_is_not_shown_as_saved():
    core = CalendarCore(None)
    _, body = create(core)
    page = text(body)
    assert SAVED_MARK not in page
    assert "The Core did not accept that" in page


def test_calendar_create_the_core_saves_is_still_shown_as_saved():
    core = CalendarCore({"status": "done", "id": "cal-test0001", "seq": 1})
    _, body = create(core)
    assert SAVED_MARK in text(body)
    assert [name for name, _ in core.calls] == [calendar_web.CREATE_ACTION]


def test_calendar_create_answer_without_a_status_is_still_shown_as_saved():
    core = CalendarCore({"id": "cal-test0001", "seq": 1})
    _, body = create(core)
    assert SAVED_MARK in text(body)


# UC-024: closing a one-off commitment


class OccasionsCore:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def fetch(self, path):
        if path == occasions_web.LIST_PATH:
            return {
                "today": "2026-12-23",
                "commitments": [
                    {"memory_id": MEMORY_ID, "person": "Sam", "kind": "visit", "due_on": "2026-12-30", "days_left": 7, "overdue": False, "version": 1}
                ],
                "held": [],
                "needs_review": 0,
            }
        if path == occasions_web.DRAFTS_PATH:
            return {"drafts": []}
        if path == occasions_web.PREFERENCES_PATH:
            return {"preferences": []}
        return None

    def post(self, path, body):
        self.calls.append((path, body))
        return self.answer(path, body) if callable(self.answer) else self.answer


def test_close_that_needs_approval_says_approval_is_required_not_yearly_text():
    core = OccasionsCore({"status": "needs_approval", "code": "approval_required", "approval_id": APPROVAL_ID})
    status, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID}, core.post, core.fetch)
    page = text(body)
    assert status == 200
    assert "stays on the list" not in page
    assert "Done." not in page
    assert "Approval is required" in page
    assert "Nothing has been closed" in page


def test_close_that_needs_approval_offers_a_control_that_continues_with_the_approval_id():
    core = OccasionsCore({"status": "needs_approval", "code": "approval_required", "approval_id": APPROVAL_ID})
    _, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID}, core.post, core.fetch)
    page = text(body)
    assert f"action='{occasions_web.DONE_PATH}'" in page
    assert f"name='approval_id' value='{APPROVAL_ID}'" in page
    assert f"name='memory_id' value='{MEMORY_ID}'" in page


def test_continue_control_sends_the_approval_id_to_the_done_route():
    core = OccasionsCore({"closed": True, "memory_id": MEMORY_ID})
    _, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID, "approval_id": APPROVAL_ID}, core.post, core.fetch)
    assert core.calls == [(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID, "approval_id": APPROVAL_ID})]
    assert "Done." in text(body)


def test_continue_that_still_needs_approval_is_not_shown_as_closed():
    core = OccasionsCore({"status": "needs_approval", "code": "approval_required", "approval_id": APPROVAL_ID})
    _, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID, "approval_id": APPROVAL_ID}, core.post, core.fetch)
    page = text(body)
    assert "Done." not in page
    assert "Approval is required" in page


def test_close_that_needs_approval_without_an_approval_id_offers_no_continue_control():
    core = OccasionsCore({"status": "needs_approval", "code": "approval_required"})
    _, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID}, core.post, core.fetch)
    page = text(body)
    assert "Approval is required" in page
    assert "name='approval_id'" not in page


def test_plain_one_off_close_still_says_done():
    core = OccasionsCore({"closed": True, "memory_id": MEMORY_ID})
    _, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID}, core.post, core.fetch)
    assert "Done." in text(body)
    assert core.calls == [(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID})]


def test_yearly_close_without_approval_still_says_the_date_stays():
    core = OccasionsCore({"closed": False, "memory_id": MEMORY_ID})
    _, body = occasions_web.handle(occasions_web.DONE_PATH, {"memory_id": MEMORY_ID}, core.post, core.fetch)
    assert "A yearly date stays on the list." in text(body)
