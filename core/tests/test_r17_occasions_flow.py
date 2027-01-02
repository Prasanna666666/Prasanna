"""R17 (23 Dec 2026): on the dates page the held record's version prefills the repair form, a held-record discard that needs approval
says so (it does not say the record was removed), and Continue approves it and retries the discard once. Synthetic data only; the Core is a stub."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_occasions_web as web

APPROVE = "/v1/actions/approve"
HELD = "/v1/occasions/held"
MEMORY = "mem-aaaaaaaaaaaaaaaa"
LIST = {
    "today": "2026-11-20",
    "commitments": [],
    "held": [{"memory_id": MEMORY, "reason": "edited", "version": 4}],
    "needs_review": 1,
}


class Core:
    def __init__(self, discard_answers):
        self.calls = []
        self.discard_answers = list(discard_answers)

    def fetch(self, path):
        if path == web.PREFERENCES_PATH:
            return {"preferences": []}
        if path == web.DRAFTS_PATH:
            return {"drafts": []}
        return LIST if path == web.LIST_PATH else None

    def post(self, path, body):
        self.calls.append((path, body))
        if path == APPROVE:
            return {"granted": True}
        if path == web.HELD_DISCARD_PATH:
            return self.discard_answers.pop(0)
        return None


def test_the_repair_form_is_prefilled_with_the_held_version():
    core = Core([])
    html = web.page(core.post, core.fetch).decode("utf-8")
    assert "name='expected_version'" in html and "value='4'" in html


def test_a_held_discard_that_needs_approval_is_not_reported_as_removed():
    core = Core([{"status": "needs_approval", "approval_id": "0123456789abcdef", "code": "category_3"}])
    status, body = web.handle(web.HELD_DISCARD_PATH, {"memory_id": MEMORY}, core.post, core.fetch)
    html = body.decode("utf-8")
    assert status == 200
    assert "Held record removed." not in html
    assert "Approval required" in html and "name='retry' value='held'" in html


def test_continue_grants_the_approval_then_retries_the_held_discard_once():
    core = Core([{"discarded": True}])
    status, body = web.handle(
        APPROVE,
        {"memory_id": MEMORY, "approval_id": "0123456789abcdef", "retry": "held"},
        core.post,
        core.fetch,
    )
    assert status == 200
    paths = [path for path, _ in core.calls]
    assert paths == [APPROVE, web.HELD_DISCARD_PATH]
    assert core.calls[1][1] == {"memory_id": MEMORY, "approval_id": "0123456789abcdef"}
    assert "Held record removed." in body.decode("utf-8")


def test_a_held_discard_that_was_not_removed_says_so():
    core = Core([{"discarded": False}])
    _, body = web.handle(web.HELD_DISCARD_PATH, {"memory_id": MEMORY}, core.post, core.fetch)
    assert "Nothing was removed." in body.decode("utf-8")
