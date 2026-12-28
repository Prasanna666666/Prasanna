"""Round 11 wiring on the local website (items 1-7 of the wiring brief): Health, Finance, Calendar, mail routes, chat Stop, the
receipts and bulk page, and the core link's allow-lists. Synthetic data only: a fake Core that records every call, loopback HTTP,
temporary folders and a test key. Nothing touches a real Core, Keychain or mail store."""

import http.client
import http.server
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_core_link  # noqa: E402
import atlas_mail_web  # noqa: E402
import atlas_web  # noqa: E402

TASK_ID = "abcdefgh1234"
ACTION_ID = "0123456789abcdef"
ENTRY_ID = "manual-fin-12345678-ABCD-EF01-2345-678901234567"
MED_HINT = "Synthetic medicine QX7"


class FakeCore:
    """Stands in for the signed Core link. Every call is recorded; answers are canned and synthetic."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.calendar_answer = {"status": "done"}
        self.bulk_answer = {"status": "done", "code": "", "preview_id": "0123456789abcdef", "set_digest": "a" * 64, "count": 2, "items": []}

    def post(self, path, body):
        self.calls.append(("post", path, body))
        if path == "/v1/health/medication-log":
            return {"status": "saved"}
        if path == "/v1/finance/statement-reconcile":
            return {"matched": [], "only_statement": [], "only_ledger": [], "ambiguous": []}
        if path == "/v1/finance/entry/remove":
            return {"id": body["id"], "status": "removed"}
        return {"status": "saved", "imported": 1, "duplicates": 0, "skipped": 0}

    def fetch(self, path):
        self.calls.append(("fetch", path))
        if path == "/v1/health/summary":
            return {"state": "ready", "reading_count": 1, "measures": [], "computed_by_code": True}
        if path == "/v1/health/medication-log":
            return {"entries": [{"id": "med-0001-0002", "recorded_at": "2026-12-01", "name": MED_HINT, "note": ""}], "has_earlier": False}
        if path == "/v1/finance/summary":
            return {"state": "empty", "currency": "EUR", "transaction_count": 0, "months": [], "latest": {}, "computed_by_code": True}
        if path == atlas_core_link.CONSENT_PATH:
            return {"grants": []}
        if path == atlas_web.INTERNET_PATH:
            return {"enabled": False}
        if path == "/v1/records/calendar":
            return {"records": []}
        return None

    def calendar_act(self, name, payload):
        self.calls.append(("calendar", name, payload))
        return self.calendar_answer

    def receipts_page(self, cursor=""):
        self.calls.append(("receipts", cursor))
        receipt = {"action_id": ACTION_ID, "action": "calendar.create", "status": "done", "undo": "available", "at": None}
        return {"receipts": [receipt], "total": 1, "offset": 0, "next": None, "previous": None}

    def undo(self, action_id):
        self.calls.append(("undo", action_id))
        return {"status": "done", "code": "", "action_id": action_id}

    def bulk(self, path, body):
        self.calls.append(("bulk", path, body))
        return self.bulk_answer

    def task(self, task_id, part):
        return {"state": "running", "terminal_reason": ""} if part == "" else None

    def enable(self, source, nonce):
        return None

    def apple_action(self, name, payload):
        return None


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    docs = tmp_path / "docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)
    core = FakeCore()
    site.core_fetch, site.core_post, site.core_link = core.fetch, core.post, core
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield site, core, server.server_address[1]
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


def form(fields: dict) -> tuple[bytes, dict]:
    body = urllib.parse.urlencode(fields).encode()
    return body, {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(body))}


def mail_site(tmp_path):
    """A MailSite over synthetic, empty stores: the test key is random and nothing reads Apple Mail."""
    import os

    from atlas_core import mail_compose, mail_search
    from atlas_core.actions import ActionGateway

    key = os.urandom(32)
    return atlas_mail_web.MailSite(
        messages=list,
        index=mail_search.AttachmentIndex(tmp_path / "idx", key),
        drafts=mail_compose.DraftStore(tmp_path / "drafts", key),
        gateway=ActionGateway(),
    )


# ---- item 1: Health -------------------------------------------------------------------------------------------------


def test_health_page_shows_medication_entries_and_the_signed_forms(served):
    site, core, port = served
    status, _, body = request(port, "GET", "/health?view=records", site)
    assert status == 200 and MED_HINT in body
    assert "action='/health/readings'" in body and "action='/health/medication-log/remove'" in body
    assert ("fetch", "/v1/health/medication-log") in core.calls


def test_health_forms_are_hidden_without_a_core_link(served):
    site, _, port = served
    site.core_link = None
    _, _, body = request(port, "GET", "/health?view=records", site)
    assert "action='/health/readings'" not in body and "Import and entry are not available" in body


@pytest.mark.parametrize(
    ("path", "fields", "core_path"),
    [
        (
            "/health/readings",
            {"observed_at": "2026-12-01T08:00:00Z", "measure": "weight", "unit": "kg", "value": "71.5", "basis": "measured"},
            "/v1/health/readings",
        ),
        ("/health/medication-log", {"name": MED_HINT, "recorded_at": "2026-12-01", "note": "synthetic"}, "/v1/health/medication-log"),
        ("/health/medication-log/remove", {"id": "med-0001-0002"}, "/v1/health/medication-log/remove"),
        ("/health/import/apple-export", {"path": "/synthetic/export.xml", "first": "2026-01-01", "last": "2026-01-31"}, "/v1/health/import/apple-export"),
    ],
)
def test_health_post_forwards_to_the_core_route(served, path, fields, core_path):
    site, core, port = served
    body, headers = form(fields)
    status, _, page = request(port, "POST", path, site, body=body, headers=headers)
    assert status == 200 and "Health" in page
    sent = [call for call in core.calls if call[0] == "post" and call[1] == core_path]
    assert sent, core.calls
    assert all(key in sent[0][2] for key in fields)


def test_health_csv_upload_is_forwarded_as_text(served):
    site, core, port = served
    boundary = "synthetic-boundary-42"
    payload = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="readings.csv"\r\nContent-Type: text/csv\r\n\r\n'
        "measure,value\r\nweight,71.5\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(payload))}
    status, _, _ = request(port, "POST", "/health/import-csv", site, body=payload, headers=headers)
    assert status == 200
    sent = [call for call in core.calls if call[0] == "post" and call[1] == "/v1/health/import-csv"]
    assert sent and "weight,71.5" in sent[0][2]["csv"]


def test_health_post_without_the_cookie_reaches_no_core_route(served):
    site, core, port = served
    body, headers = form({"name": MED_HINT, "recorded_at": "2026-12-01"})
    status, _, _ = request(port, "POST", "/health/medication-log", site, body=body, headers=headers, cookie=False)
    assert status == 403 and not [call for call in core.calls if call[0] == "post"]


# ---- item 2: Finance -------------------------------------------------------------------------------------------------


def test_finance_page_offers_forms_when_the_core_post_is_wired(served):
    site, _, port = served
    _, _, body = request(port, "GET", "/finance?view=records", site)
    assert "/finance/entry" in body


def test_finance_remove_is_sent_to_the_core_removal_route(served):
    site, core, port = served
    body, headers = form({"id": ENTRY_ID})
    status, _, page = request(port, "POST", "/finance/remove", site, body=body, headers=headers)
    assert status == 200 and "Removed." in page
    assert ("post", "/v1/finance/entry/remove", {"id": ENTRY_ID}) in core.calls


def test_finance_reconcile_posts_the_statement_route(served):
    site, core, port = served
    lists = '{"statement": [], "ledger": []}'
    body, headers = form({"lists": lists})
    status, _, page = request(port, "POST", "/finance/reconcile", site, body=body, headers=headers)
    assert status == 200 and "Reconciled." in page
    assert any(call[0] == "post" and call[1] == "/v1/finance/statement-reconcile" for call in core.calls)


def test_finance_post_without_the_cookie_is_refused(served):
    site, core, port = served
    body, headers = form({"id": ENTRY_ID})
    status, _, _ = request(port, "POST", "/finance/remove", site, body=body, headers=headers, cookie=False)
    assert status == 403 and not core.calls


# ---- item 3: Calendar ------------------------------------------------------------------------------------------------


def test_calendar_page_renders_with_the_create_form(served):
    site, _, port = served
    status, _, body = request(port, "GET", "/calendar", site)
    assert status == 200 and "/calendar/create" in body


def test_calendar_create_goes_through_the_core_action_with_a_fresh_key(served):
    site, core, port = served
    body, headers = form({"title": "Synthetic review", "day": "2030-06-01", "start": "09:00", "end": "10:00", "zone": "Etc/UTC"})
    status, _, page = request(port, "POST", "/calendar/create", site, body=body, headers=headers)
    assert status == 200 and "Event saved" in page
    acts = [call for call in core.calls if call[0] == "calendar"]
    assert acts and acts[0][1] == "calendar.create" and acts[0][2]["title"] == "Synthetic review"


def test_calendar_link_refuses_any_other_action_name():
    class Client:
        def post_json(self, path, body):
            raise AssertionError("must not be sent")

    link = atlas_core_link.CoreLink(Client())
    assert link.calendar_act("ledger.delete", {}) is None


def test_calendar_link_sends_calendar_create_with_a_key():
    sent = []

    class Client:
        def post_json(self, path, body):
            sent.append((path, body))
            return {"status": "done"}

    assert atlas_core_link.CoreLink(Client()).calendar_act("calendar.create", {"title": "x"}) == {"status": "done"}
    path, body = sent[0]
    assert path == "/v1/actions" and body["action"] == "calendar.create" and len(body["idempotency_key"]) >= 8


def test_calendar_records_are_readable_through_the_link():
    class Client:
        def get(self, path):
            return {"records": []} if path == "/v1/records/calendar" else None

    assert atlas_core_link.CoreLink(Client()).fetch("/v1/records/calendar") == {"records": []}


# ---- item 4: Mail ----------------------------------------------------------------------------------------------------


def test_mail_route_is_the_search_page_not_a_redirect(served, tmp_path):
    site, _, port = served
    status, _, body = request(port, "GET", "/mail", site)
    assert status == 200 and "name='q'" not in body  # no MailSite in this site: the not-connected page, not a redirect
    site.mail = mail_site(tmp_path)
    status, reply, body = request(port, "GET", "/mail", site)
    assert status == 200 and "name='q'" in body and "Location" not in reply


def test_mail_attachment_and_purge_routes_answer_without_a_mail_site(served):
    site, _, port = served
    status, _, _ = request(port, "GET", "/mail/attachment?id=x&name=y", site)
    assert status == 200
    body, headers = form({})
    status, _, page = request(port, "POST", "/mail/purge", site, body=body, headers=headers)
    assert status == 200 and "not connected" in page.lower()


def test_mail_draft_delete_route_answers_without_a_mail_site(served):
    site, _, port = served
    body, headers = form({"id": "draft-0001"})
    status, _, page = request(port, "POST", "/mail/draft/delete", site, body=body, headers=headers)
    assert status == 200 and "not connected" in page.lower()


# ---- item 5: chat Stop -----------------------------------------------------------------------------------------------


def test_core_link_allows_the_task_cancel_pattern_only():
    sent = []

    class Client:
        def post_json(self, path, body):
            sent.append(path)
            return {"ok": True}

    link = atlas_core_link.CoreLink(Client())
    assert link.post(f"/v1/tasks/{TASK_ID}/cancel", {}) == {"ok": True}
    assert link.post(f"/v1/tasks/{TASK_ID}/cancel/extra", {}) is None
    assert link.post("/v1/tasks/short/cancel", {}) is None
    assert sent == [f"/v1/tasks/{TASK_ID}/cancel"]


def test_chat_stop_route_returns_to_the_task_block(served):
    site, _, port = served
    body, headers = form({"task": TASK_ID})
    status, reply, _ = request(port, "POST", "/chat/stop", site, body=body, headers=headers)
    assert status == 303 and f"task={TASK_ID}" in urllib.parse.unquote(reply["Location"])


# ---- item 6: receipts, undo and bulk ----------------------------------------------------------------------------------


def test_actions_page_lists_receipts_with_an_undo_button(served):
    site, core, port = served
    status, _, body = request(port, "GET", "/actions", site)
    assert status == 200 and ACTION_ID in body and "action='/actions/undo'" in body
    assert ("receipts", "") in core.calls


def test_undo_posts_the_action_and_returns_to_the_receipts(served):
    site, core, port = served
    body, headers = form({"action_id": ACTION_ID})
    status, reply, _ = request(port, "POST", "/actions/undo", site, body=body, headers=headers)
    assert status == 303 and urllib.parse.unquote(reply["Location"]).startswith("/actions?notice=")
    assert ("undo", ACTION_ID) in core.calls


def test_bulk_preview_builds_the_core_body_for_each_kind(served):
    site, core, port = served
    body, headers = form({"domain": "calendar", "kind": "rename", "ids": "rec-1, rec-2", "find": "old", "replace": "new"})
    status, _, page = request(port, "POST", "/actions/bulk/preview", site, body=body, headers=headers)
    assert status == 200 and "name='preview_id'" in page and "/actions/bulk/execute" in page
    sent = [call for call in core.calls if call[0] == "bulk"][-1]
    assert sent[1] == "/v1/actions/bulk/preview"
    assert sent[2] == {"kind": "rename", "domain": "calendar", "ids": ["rec-1", "rec-2"], "find": "old", "replace": "new"}


def test_bulk_execute_sends_exactly_the_previewed_set(served):
    site, core, port = served
    fields = {"preview_id": "0123456789abcdef", "set_digest": "a" * 64, "count": "2"}
    body, headers = form(fields)
    request(port, "POST", "/actions/bulk/execute", site, body=body, headers=headers)
    sent = [call for call in core.calls if call[0] == "bulk"][-1]
    assert sent[1] == "/v1/actions/bulk/execute" and sent[2] == {"preview_id": fields["preview_id"], "set_digest": "a" * 64, "count": 2}


def test_bulk_status_and_undo_use_the_bulk_id(served):
    site, core, port = served
    bulk_id = "fedcba9876543210"
    for op in ("status", "undo"):
        body, headers = form({"bulk_id": bulk_id})
        request(port, "POST", f"/actions/bulk/{op}", site, body=body, headers=headers)
    sent = [call for call in core.calls if call[0] == "bulk"]
    assert [call[1] for call in sent] == ["/v1/actions/bulk/status", "/v1/actions/bulk/undo"]
    assert all(call[2] == {"bulk_id": bulk_id} for call in sent)


def test_bulk_execute_without_a_count_sends_nothing(served):
    site, core, port = served
    body, headers = form({"preview_id": "0123456789abcdef", "set_digest": "a" * 64})
    status, _, page = request(port, "POST", "/actions/bulk/execute", site, body=body, headers=headers)
    assert status == 200 and "did not run" in page
    assert not [call for call in core.calls if call[0] == "bulk"]


def test_core_link_bulk_refuses_paths_outside_the_bulk_set():
    class Client:
        def post_json(self, path, body):
            raise AssertionError("must not be sent")

    assert atlas_core_link.CoreLink(Client()).bulk("/v1/actions/approve", {}) is None


def test_receipt_cursor_must_have_the_core_shape():
    class Client:
        def get(self, path):
            raise AssertionError("must not be sent")

    assert atlas_core_link.CoreLink(Client()).receipts_page("../../etc") is None
