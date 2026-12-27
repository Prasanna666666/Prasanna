"""PRD-4-01, PRD-Q10, PRD-P09: the website's approval queue, exact calculation and invoice recommendation over a real Core. SYNTHETIC data."""

from __future__ import annotations

import http.client
import http.server
import re
import sys
import threading
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_home_web
import atlas_web
import pytest
from test_memory import MemoryWorld

PAYLOAD = {"to": "alex@example.invalid", "event": "synthetic-event"}
INVOICE = "Invoice 42 from Larkspur Heating is due on 2027-01-10.\n\nThank you.\n"
QUESTION = "When is invoice 42 due?"


@pytest.fixture
def site(tmp_path):
    world = MemoryWorld(tmp_path)
    (world.docs / "invoice.txt").write_text(INVOICE, encoding="utf-8")
    world.runtime.current = "due"
    world.runtime.scripts["due"] = {"mode": "honest_all", "lang": "en", "answer": "Invoice 42 is due on 2027-01-10.", "quotes": ["2027-01-10"]}
    core = world.build()
    core.start()
    yield world, core, atlas_core_link.CoreLink(world.client())
    world.close()


def _hold(link, key: str) -> None:
    held = link._client.post_json("/v1/actions", {"action": "calendar.send_invitation", "payload": PAYLOAD, "idempotency_key": key})
    assert held["status"] == "needs_approval"


def _forms(panel: str) -> dict[str, str]:
    found = re.search(r"name='approval_id' value='([0-9a-f]{16})'><input type='hidden' name='digest' value='([0-9a-f]{64})'", panel)
    assert found
    return {"approval_id": found.group(1), "digest": found.group(2)}


def test_the_queue_shows_the_exact_draft_and_approval_runs_it_once(site):
    world, _core, link = site
    assert "Nothing is waiting" in atlas_home_web.approvals_panel(link)
    _hold(link, "synthetic-invitation-1")
    panel = atlas_home_web.approvals_panel(link)
    assert "calendar.send_invitation" in panel and PAYLOAD["to"] in panel and PAYLOAD["event"] in panel
    assert world.sent == []  # showing the queue approves nothing
    assert "Waiting for you" in atlas_home_web.decisions_panel(link)
    form = _forms(panel)
    changed = atlas_home_web.decide(link, {**form, "digest": "0" * 64}, approve=True)
    assert "Nothing was decided" in changed and world.sent == []
    notice = atlas_home_web.decide(link, form, approve=True)
    assert "Approved and run once" in notice and world.sent == [PAYLOAD]
    assert "Nothing was decided" in atlas_home_web.decide(link, form, approve=True) and world.sent == [PAYLOAD]  # single use
    receipt = re.search(r"Receipt ([0-9a-f]{16})", notice).group(1)
    page = atlas_home_web.actions_page(True, link.receipts_page("", receipt), approvals=atlas_home_web.approvals_panel(link)).decode()
    assert receipt in page and "approved by you (approval " + form["approval_id"] in page
    history = atlas_home_web.decisions_panel(link, "invitation")
    assert "Approved and used once" in history and PAYLOAD["to"] not in history
    assert "No approval decisions match" in atlas_home_web.decisions_panel(link, "nothinglikethis")


def test_declining_runs_nothing_and_is_recorded(site):
    world, _core, link = site
    _hold(link, "synthetic-invitation-2")
    form = _forms(atlas_home_web.approvals_panel(link))
    assert atlas_home_web.decide(link, form, approve=False) == "Declined. Nothing was run."
    assert world.sent == [] and "Nothing is waiting" in atlas_home_web.approvals_panel(link)
    assert "Declined" in atlas_home_web.decisions_panel(link)


@pytest.mark.parametrize(
    ("form", "expected"),
    [
        ({"kind": "arithmetic", "a": ".1+.2"}, "Result: 0.3<"),
        ({"kind": "convert", "a": "2.5", "b": "km", "c": "m"}, "Result: 2500 m<"),
        ({"kind": "add_months", "a": "2027-01-31", "b": "1"}, "Result: 2027-02-28<"),
    ],
)
def test_an_exact_calculation_is_the_cores_code_result_with_its_method(site, form, expected):
    _world, _core, link = site
    block = atlas_home_web.compute_block(link, form)
    assert expected in block and "not a model" in block and "exact_code_v1" in block
    assert ("Clamped" in block) == (form["kind"] == "add_months")


def test_an_ambiguous_number_is_refused_not_guessed(site):
    _world, _core, link = site
    assert "Not calculated" in atlas_home_web.compute_block(link, {"kind": "arithmetic", "a": "1,250"})


def _ask(world, core, link) -> str:
    world.enable(core, "documents")
    world.wait_indexed(core)
    task_id = atlas_chat_web.start(link, QUESTION)
    assert task_id
    deadline = time.monotonic() + 60
    while link.task(task_id, "")["state"] not in atlas_chat_web.TERMINAL:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return task_id


def test_an_invoice_due_date_is_a_recommendation_with_its_passage_and_a_proposal_only(site):
    world, core, link = site
    task_id = _ask(world, core, link)
    block = atlas_chat_web.recommendation_block(link, world.docs, task_id)
    assert "<h2>Recommendation</h2>" in block and "by 2027-01-10" in block and "Proposal only" in block
    assert "Invoice 42 from Larkspur Heating is due on 2027-01-10." in block and "Why:" in block and f"/source?task={task_id}" in block
    assert link.receipts_page()["receipts"] == []  # nothing is performed by showing it
    digest = re.search(r"name='digest' value='([0-9a-f]{64})'", block).group(1)
    assert "Nothing was done" in atlas_chat_web.act_on_recommendation(link, world.docs, {"task": task_id, "digest": "0" * 64})
    done = atlas_chat_web.act_on_recommendation(link, world.docs, {"task": task_id, "digest": digest})
    receipt = re.search(r"/actions\?receipt=([0-9a-f]{16})", done).group(1)
    rows = link.receipts_page("", receipt)["receipts"]
    assert [(row["action"], row["status"]) for row in rows] == [("calendar.create", "done")]


def test_a_changed_source_leaves_only_a_labelled_unsupported_suggestion(site):
    world, core, link = site
    task_id = _ask(world, core, link)
    (world.docs / "invoice.txt").write_text(INVOICE.replace("01-10", "03-01"), encoding="utf-8")
    block = atlas_chat_web.recommendation_block(link, world.docs, task_id)
    assert "<h2>Recommendation</h2>" not in block and "Add this calendar event" not in block
    assert block == "" or "Unsupported suggestion" in block  # the Core may withhold the whole answer once its source changed


def test_an_answer_without_a_checked_passage_is_labelled_unsupported():
    class Link:
        def task(self, task_id, part):
            return {"objective": QUESTION} if not part else {"answer": "Invoice 42 is due on 2027-01-10.", "citations": []}

    block = atlas_chat_web.recommendation_block(Link(), Path("."), "synthetic-task")
    assert "Unsupported suggestion" in block and "Not a recommendation" in block and "<form" not in block


def test_the_pages_work_over_http_with_the_owner_cookie_only(site, tmp_path):
    world, _core, link = site
    owner = atlas_web.Site(world.docs, save_topics=False)
    owner.core_link, owner.core_fetch, owner.core_post = link, link.fetch, link.post
    atlas_web.Handler.site = owner
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request(method, path, fields=None, *, cookie=True):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        headers = {"Host": "127.0.0.1", "Content-Type": "application/x-www-form-urlencoded"}
        if cookie:
            headers["Cookie"] = f"atlas_token={owner.token}"
        conn.request(method, path, body=urllib.parse.urlencode(fields or {}), headers=headers)
        reply = conn.getresponse()
        result = reply.status, reply.getheader("Location"), reply.read().decode("utf-8", "replace")
        conn.close()
        return result

    try:
        _hold(link, "synthetic-invitation-3")
        status, _, page = request("GET", "/actions")
        assert status == 200 and "Waiting for your approval" in page and PAYLOAD["to"] in page and "Approval history" in page
        form = _forms(page)
        assert request("POST", "/actions/approve", form, cookie=False)[0] == 403 and world.sent == []
        status, location, _ = request("POST", "/actions/approve", form)
        assert status == 303 and "Approved" in urllib.parse.unquote_plus(location) and world.sent == [PAYLOAD]
        assert "Approved and used once" in request("POST", "/actions/decisions", {"query": "invitation"})[2]
        assert "Exact calculation (no model)" not in request("GET", "/home")[2]  # the calculator is no longer on Home; /compute still answers below
        assert "Result: 0.3<" in request("POST", "/compute", {"kind": "arithmetic", "a": ".1+.2"})[2]
    finally:
        server.shutdown()
        server.server_close()
        owner.close()
