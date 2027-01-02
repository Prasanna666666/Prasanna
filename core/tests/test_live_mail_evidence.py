"""Live Gmail evidence is shared by chat and page summaries without a mailbox index."""

from __future__ import annotations

import hashlib

from conftest import World, grant
from test_api import Harness
from test_insights import _money

from atlas_core.api import CoreApi
from atlas_core.app import _Retriever, _Sources
from atlas_core.consent import ConsentService
from atlas_core.errors import CoreError
from atlas_core.live_mail_evidence import LiveMailEvidence
from atlas_core.pages import attachments_visual


class Clients:
    def active_owner(self):
        return "owner"

    def is_owner(self, owner):
        return owner == "owner"


class Access:
    def __init__(self, attachments=True):
        self.grants = {"mail": "mail-grant"}
        if attachments:
            self.grants["mail_attachment"] = "attachment-grant"

    def grant_id(self, source):
        return self.grants.get(source)

    def retain_granted(self, observed):
        return {source for source, grant in observed.items() if self.grants.get(source) == grant}


class ProviderPort:
    def __init__(self, access=None):
        self.access = access
        self.calls = []
        self.queries = []
        self.stamp = 0
        self.message = b"synthetic original message"
        self.digest = hashlib.sha256(self.message).hexdigest()

    def request(self, owner, provider, operation, body, current):
        assert owner == "owner" and provider == "gmail"
        assert current()
        self.calls.append(operation)
        if operation == "search":
            self.queries.append(body["query"])
            return {"ticket": "selected-ticket", "count": 1, "partial": False}, current
        if operation == "preview":
            return {
                "message_id": "msg123",
                "text": "Invoice AC-21 is 500 EUR.",
                "subject": "Invoice",
                "sender": "billing@example.invalid",
                "date": "2026-12-01T09:00:00+00:00",
                "original_sha256": self.digest,
            }, current
        if operation == "attachments":
            return {
                "original_sha256": self.digest,
                "choices": [
                    {
                        "part": "1",
                        "name": "invoice.txt",
                        "status": "previewed",
                        "text": "Invoice total 500.00 EUR. Payment due by 2027-01-31.",
                        "partial": False,
                    }
                ],
            }, current
        raise AssertionError(operation)

    def link_stamp(self, owner, provider, current):
        return self.stamp

    def message_ids(self, owner, provider, ticket):
        return ("msg123",)

    def evidence_preview(self, owner, provider, ticket, position, current):
        return self.request(owner, provider, "preview", {"ticket": ticket, "position": position}, current)


def test_chat_mail_passages_are_provider_backed_and_citations_reopen_the_exact_message():
    access, port = Access(), ProviderPort()
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))
    retriever = _Retriever({})
    retriever.set_live_mail(live)
    passages = list(retriever.search("mail", "invoice"))

    assert passages
    assert any(passage["evidence"]["locator"]["message_part"] == "body" for passage in passages)
    evidence = passages[0]["evidence"]
    assert evidence["source_type"] == "mail"
    sources = _Sources({})
    sources.set_live_mail(live)
    source = sources.get(evidence["source_id"])
    assert source is not None and "Invoice AC-21 is 500 EUR." in source.text
    assert port.calls == ["search", "preview"]  # a citation is read from the snapshot, with no provider request


def test_chat_attachment_passages_require_both_grants_and_use_the_quarantined_preview():
    access, port = Access(), ProviderPort()
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))
    retriever = _Retriever({})
    retriever.set_live_mail(live)
    passages = list(retriever.search("mail_attachment", "invoice"))

    assert len(passages) == 1
    evidence = passages[0]["evidence"]
    assert evidence["source_type"] == "mail_attachment"
    sources = _Sources({})
    sources.set_live_mail(live)
    source = sources.get(evidence["source_id"])
    assert source is not None and "Invoice total 500.00 EUR." in source.text
    assert port.calls.count("attachments") == 1


def test_attachment_retrieval_fails_closed_without_the_distinct_attachment_grant():
    access, port = Access(attachments=False), ProviderPort()
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))

    assert live.search("mail_attachment", "invoice") == []
    assert "attachments" not in port.calls


def test_pages_and_dashboards_use_the_same_live_connector_for_mail_and_attachment_facts():
    access, port = Access(), ProviderPort()
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))

    consent = ConsentService(None, None, {})
    consent.set_live_mail(live)
    mail = consent.list_useful_mail()
    attachments = consent.list_mail_attachments()

    from atlas_core.mail import source_id_for

    assert mail == {
        "state": "available",
        "items": [
            {
                "source_id": source_id_for("gmail:msg123"),
                "kind": "bill",
                "sender": "billing@example.invalid",
                "date": "2026-12-01T09:00:00Z",
                "amount": "500.00",  # "500 EUR": a whole figure with its currency is money
                "due": None,
            }
        ],
    }
    assert live.get(mail["items"][0]["source_id"]) is not None
    assert attachments["state"] == "available"
    assert attachments["items"] == [
        {
            "name": "invoice.txt",
            "type": "txt",
            "amount": "500.00",
            "currency": "EUR",
            "due": "2027-01-31",
            "sender": "billing@example.invalid",
            "date": "2026-12-01T09:00:00+00:00",
        }
    ]


def test_attachment_fact_read_is_withheld_if_the_attachment_grant_changes_during_the_provider_read():
    access = Access()
    port = ProviderPort()

    original_request = port.request

    def request(owner, provider, operation, body, current):
        result, valid = original_request(owner, provider, operation, body, current)
        if operation == "attachments":
            access.grants.pop("mail_attachment", None)
        return result, valid

    port.request = request
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))

    assert live.list_mail_attachments() == {"state": "not_connected", "items": []}


def test_page_and_dashboard_delivery_rechecks_both_mail_grant_generations():
    class Service:
        def __init__(self):
            self.grants = {"mail": "mail-v1", "mail_attachment": "attachment-v1"}

        def source_read_stamp(self, scope):
            source = scope[0]
            grant = self.grants.get(source)
            return () if grant is None else ((source, (grant,)),)

    api = object.__new__(CoreApi)
    api._service = Service()
    stamps = api._mail_source_stamps(True)

    api._check_mail_source_stamps(stamps)
    api._service.grants["mail_attachment"] = "attachment-v2"

    try:
        api._check_mail_source_stamps(stamps)
    except CoreError as error:
        assert error.code == "source_denied"
    else:
        raise AssertionError("a revoked/replaced attachment grant must withhold page output")


def test_page_attachment_facts_ignore_blocked_or_unreviewed_parts():
    access, port = Access(), ProviderPort()
    original_request = port.request

    def request(owner, provider, operation, body, current):
        result, valid = original_request(owner, provider, operation, body, current)
        if operation == "attachments":
            result["choices"][0]["status"] = "blocked"
        return result, valid

    port.request = request
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))

    assert live.list_mail_attachments() == {"state": "available", "items": []}


def test_only_pages_with_an_inbox_area_read_live_mail():
    access, port = Access(), ProviderPort()
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))
    consent = ConsentService(None, None, {})
    consent.set_live_mail(live)

    class Service:
        def page_areas(self, page):
            return ("inbox",) if page == "today" else ()

        def page_attachment_pages(self):
            return ()

    api = object.__new__(CoreApi)
    api._service = Service()
    api._consent = consent
    api._day_port = None
    api._travel_evidence_port = None
    api._trip_weather_port = None
    api._trip_map_port = None
    api._trip_records_port = None
    api._photo_timeline_port = None
    api._connectors = None

    for page in ("money", "health", "photos", "energy", "travel", "documents"):
        assert "inbox" not in api._page_inputs(page, True, lambda _area: True), page
    assert port.calls == []
    for page in ("today",):
        inputs = api._page_inputs(page, True, lambda _area: True)
        assert inputs["inbox"]["state"] == "available", page
        assert inputs["inbox"]["items"], page
        assert inputs["inbox"]["attachments"] == [
            {
                "name": "invoice.txt",
                "type": "txt",
                "amount": "500.00",
                "currency": "EUR",
                "due": "2027-01-31",
                "sender": "billing@example.invalid",
                "date": "2026-12-01T09:00:00+00:00",
            }
        ], page


def _page_harness(tmp_path, *, attachment_grant=True):
    grants = [grant("finance"), grant("mail")]
    if attachment_grant:
        grants.append(grant("mail_attachment"))
    harness = Harness(World(tmp_path, grants))
    consent = ConsentService(None, None, {})
    consent.set_live_mail(LiveMailEvidence(ProviderPort(), Clients(), Access(attachments=attachment_grant), ("gmail",)))
    consent.list_documents = lambda: {"documents": [{"source_id": "d0000000000000000000000000000001", "title": "Plan.pdf", "modified": "2026-12-01T09:00:00Z"}]}
    harness.api._consent = consent
    harness.w.service.finance_summary = lambda: _money("100.00", "125.50")
    return harness


def test_money_and_documents_pages_render_attachment_facts_from_the_live_connector(tmp_path):
    harness = _page_harness(tmp_path)
    status, money = harness.json("GET", "/v1/pages/money", version="1.1")
    assert status == 200
    bill = next(visual for visual in money["visuals"] if visual["title"] == "Bills in mail attachments (EUR)")
    assert bill["value"] == "EUR 500.00"
    assert bill["items"] == [{"label": "invoice.txt", "value": "EUR 500.00 due 2027-01-31"}]

    status, documents = harness.json("GET", "/v1/pages/documents", version="1.1")
    assert status == 200
    attachments = next(visual for visual in documents["visuals"] if visual["title"] == "Mail attachments")
    assert attachments["items"][0]["label"] == "invoice.txt"
    assert "EUR 500.00" in attachments["items"][0]["value"]
    assert "due 2027-01-31" in attachments["items"][0]["value"]


def test_money_page_omits_live_attachment_facts_without_the_separate_grant(tmp_path):
    harness = _page_harness(tmp_path, attachment_grant=False)
    status, money = harness.json("GET", "/v1/pages/money", version="1.1")

    assert status == 200
    assert not any(visual["title"] == "Bills in mail attachments" for visual in money["visuals"])


def test_partial_attachment_extracts_never_enter_chat_or_page_evidence():
    access, port = Access(), ProviderPort()
    original_request = port.request

    def request(owner, provider, operation, body, current):
        result, valid = original_request(owner, provider, operation, body, current)
        if operation == "attachments":
            result["choices"][0]["partial"] = True
        return result, valid

    port.request = request
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))

    assert live.search("mail_attachment", "invoice") == []
    assert live.list_mail_attachments() == {"state": "available", "items": []}


def test_omitted_attachment_parts_withhold_live_results_instead_of_claiming_complete_coverage():
    access, port = Access(), ProviderPort()
    original_request = port.request

    def request(owner, provider, operation, body, current):
        result, valid = original_request(owner, provider, operation, body, current)
        if operation == "attachments":
            result["omitted"] = 1
        return result, valid

    port.request = request
    live = LiveMailEvidence(port, Clients(), access, ("gmail",))

    assert live.search("mail_attachment", "invoice") == []
    assert live.list_mail_attachments() == {"state": "available", "items": []}


def test_money_attachment_visuals_never_mix_or_assume_currencies():
    visuals = attachments_visual(
        "money",
        [
            {"name": "eur.pdf", "amount": "500.00", "currency": "EUR"},
            {"name": "usd.pdf", "amount": "200.00", "currency": "USD"},
            {"name": "unknown.pdf", "amount": "100.00"},
        ],
    )

    assert [(visual["title"], visual["value"]) for visual in visuals] == [
        ("Bills in mail attachments (EUR)", "EUR 500.00"),
        ("Bills in mail attachments (USD)", "USD 200.00"),
        ("Bills in mail attachments", "1 amounts; currency not identified"),
    ]
