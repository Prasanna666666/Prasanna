from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from atlas_core.errors import CoreError
from atlas_core.evidence import StoredSource, sha256_text
from atlas_core.gate import ModelAnswer
from atlas_core.policy import PURPOSE, PolicyEngine
from atlas_core.reviewed_domain_ask import ReviewedDomainAsk, ReviewedDomainRequest
from atlas_core.values import LanguageIn


class Fixture:
    def __init__(self, domain="finance"):
        self.domain = domain
        self.grant = "original-grant"
        self.ceiling = "restricted"
        self.active = True
        self.now = datetime(2026, 12, 19, tzinfo=UTC)
        self.document = "The invoice is due Tuesday."
        self.record = StoredSource("record-" + "0" * 32, domain, "The invoice is due Thursday.", sensitivity="restricted")
        self.request = ReviewedDomainRequest(self.document, sha256_text(self.document), "When is the invoice due?", domain, self.grant)
        self.calls = []
        self.generated = 0
        self.mutate = lambda: None
        self.only_one = False
        self.bad_quote = False
        self.retrieve_empty = False
        self.ask = ReviewedDomainAsk(self, PolicyEngine(self), self, self, lambda: self.now)

    def grants_for(self, source_type):
        if source_type != self.domain or not self.grant:
            return []
        return [{"grant_id": self.grant, "purpose": PURPOSE, "expires_at": None, "revoked": False, "max_sensitivity": self.ceiling}]

    def get(self, source_id):
        return self.record if source_id == self.record.source_id else None

    def search(self, source_type, query):
        self.calls.append((source_type, query))
        record = self.record
        if not self.retrieve_empty:
            yield {
                "text": record.text,
                "evidence": {
                    "source_id": record.source_id,
                    "source_type": record.source_type,
                    "version_sha256": record.version_sha256,
                    "locator": {"kind": "span_only"},
                    "span": {"start": 0, "end": len(record.text)},
                },
            }

    def generate(self, context):
        self.generated += 1
        context.revalidate()
        assert {p["evidence"]["source_type"] for p in context.passages} == {"documents", self.domain}
        cites = tuple({"evidence": p["evidence"], "quote": p["text"]} for p in context.passages)
        if self.bad_quote:
            cites = (*cites[:1], {**cites[1], "quote": "Invented date."})
        self.mutate()
        return ModelAnswer(self.document, cites[:1] if self.only_one else cites, LanguageIn(detected="en", requested="en", confidence=0.95))

    def answer(self):
        return self.ask.answer(self.request, lambda: self.active)


@pytest.mark.parametrize("kind", ["finance", "health"])
def test_explicit_domain_only_and_exact_quotes_from_both(kind):
    f = Fixture(kind)
    report, current = f.answer()
    assert f.calls == [(kind, f.request.question)] and f.generated == 1
    assert report["status"] == "verified_quotes" and report["file_quotes"] == [f.document]
    assert report["domain_citations"][0]["quote"] == f.record.text
    assert report["domain_citations"][0]["evidence"]["version_sha256"] == f.record.version_sha256
    assert report["original_sha256"] == f.request.digest and current()


@pytest.mark.parametrize("barrier", ["withdraw", "new", "ceiling", "owner", "digest", "wrong_source"])
def test_unauthorized_input_never_reaches_retrieval_or_model(barrier):
    f = Fixture()
    if barrier == "withdraw":
        f.grant = None
    if barrier == "new":
        f.grant = "re-granted"
    if barrier == "ceiling":
        f.ceiling = "high"
    if barrier == "owner":
        f.active = False
    if barrier == "digest":
        f.request = replace(f.request, text="Different file.")
    if barrier == "wrong_source":
        f.request = replace(f.request, domain="mail")
    with pytest.raises(CoreError):
        f.answer()
    assert f.calls == [] and f.generated == 0


@pytest.mark.parametrize("change", ["grant", "version", "owner", "clock"])
def test_changes_during_model_or_before_delivery_withhold_receipt(change):
    def mutate(f):
        if change == "grant":
            f.grant = "replacement"
        if change == "version":
            f.record = replace(f.record, text="The record changed.")
        if change == "owner":
            f.active = False
        if change == "clock":
            f.now += timedelta(hours=1)

    f = Fixture()
    f.mutate = lambda: mutate(f)
    with pytest.raises(CoreError, match="source_denied"):
        f.answer()
    assert f.generated == 1

    f = Fixture()
    _, current = f.answer()
    assert current()
    mutate(f)
    assert not current()


def test_neither_source_is_returned_when_one_is_missing_or_uncited():
    f = Fixture()
    f.only_one = True
    report, _ = f.answer()
    assert report["status"] == "not_verified" and report["file_quotes"] == report["domain_citations"] == []
    f.retrieve_empty = True
    report, _ = f.answer()
    assert report["status"] == "not_verified" and f.generated == 1


def test_forged_quote_withholds_both_originals():
    f = Fixture()
    f.bad_quote = True
    report, _ = f.answer()
    assert report["status"] == "not_verified" and report["file_quotes"] == report["domain_citations"] == []


def test_signed_desktop_route_joins_live_local_record_without_starting_a_task(tmp_path):
    import json

    from core_factory import build_config
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_client import RunScripted
    from test_domains import FINANCE

    from atlas_core.api import Request
    from atlas_core.app import Core
    from atlas_core.identity import ClientRegistry, sign_request
    from atlas_core.models import ModelStore
    from atlas_core.records import InMemoryRecords
    from atlas_core.relay import RelayRefused, _declared

    owner, phone = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    registry = ClientRegistry()
    registry.register("desktop-owner", owner.public_key(), owner=True)
    registry.register("paired-phone", phone.public_key(), owner=False)
    c = build_config(tmp_path / "atlas", tmp_path / "private.sock", None)
    c.clients = registry
    c.records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), "f" * 40)}
    c.os_permissions.set("finance", "granted")
    text = "The rent agreed in the October 2026 lease is 425.00 EUR."
    c.runtime = RunScripted({"lease": {"mode": "honest_all", "lang": "en", "answer": "The records differ.", "quotes": ["425.00", "412.30"]}})
    c.runtime.current = "lease"
    weights = c.data_dir / "models" / "primary-1"
    weights.mkdir(parents=True)
    (weights / "w.safetensors").write_bytes(b"w")
    ModelStore(weights.parent, c.manifest, c.model_record_key).import_model("primary-1")
    path = "/v1/picked-text/ask-with-domain"
    core = Core(c)

    def call(method, route, payload, signer=owner, client="desktop-owner", version="1.1"):
        data = json.dumps(payload).encode()
        headers = sign_request(signer, client, method, route, data, c.clock(), version=version)
        return core.api.handle(Request(method, route, headers, data))

    try:
        assert set(core.indexes) == {"finance"}
        assert call("POST", "/v1/consent", {"sources": ["finance"]}).status == 201
        grant = core.access.grant_id("finance")
        core.indexes["finance"].scan()
        while core.indexes["finance"].run(20)["pending"]:
            pass
        payload = {
            "text": text,
            "original_sha256": sha256_text(text),
            "question": "Does the October 2026 rent payment match the October 2026 lease?",
            "domain": "finance",
            "grant_id": grant,
        }
        assert call("POST", path, payload, phone, "paired-phone").status == 403
        assert call("POST", path, payload, version="1.0").status == 404
        assert call("POST", path, payload | {"grant_id": "wrong-grant"}).status == 403
        assert call("POST", path, payload | {"text": "Other file."}).status == 400
        assert call("POST", path, payload | {"domain": "mail"}).status == 400
        assert call("POST", path, payload | {"sources": ["health"]}).status == 400
        response = call("POST", path, payload)
        result = json.loads(response.for_delivery().body)
        assert response.status == 200 and result["original_sha256"] == payload["original_sha256"]
        assert result["status"] == "verified_quotes" and result["file_quotes"] == ["425.00"]
        assert result["domain_citations"][0]["quote"] == "412.30"
        assert result["domain_citations"][0]["evidence"]["source_type"] == "finance"
        listing = core.tasks.ids_in(("queued", "running", "completed", "failed", "cancelled", "expired"))
        assert not listing and set(core.indexes) == {"finance"}
        core.designation.withdraw("finance", "fixture-withdrawal")
        refused = response.for_delivery()
        assert refused.status == 403 and b"412.30" not in refused.body and b"425.00" not in refused.body
        with pytest.raises(RelayRefused, match="path_not_forwarded"):
            _declared(b"POST /v1/picked-text/ask-with-domain HTTP/1.1\r\nHost: phone\r\nContent-Length: 2")
    finally:
        assert core.close()


def test_provider_comparison_fetches_only_selected_message_and_keeps_finance_and_question_local(tmp_path, monkeypatch):
    import base64
    import hashlib
    import json
    from time import monotonic

    from core_factory import build_config
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_client import RunScripted
    from test_domains import FINANCE

    from atlas_core import app
    from atlas_core.api import Request
    from atlas_core.identity import ClientRegistry, sign_request
    from atlas_core.models import ModelStore
    from atlas_core.provider_mail_connect import ProviderMailConnect
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_search import ProviderMailSearch
    from atlas_core.records import InMemoryRecords
    from atlas_core.relay import RelayRefused, _declared

    scope = "https://www.googleapis.com/auth/gmail.readonly"
    raw = [b"Subject: October lease\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nOctober 2026 rent on the lease is 425.00 EUR."]
    contacts = []
    secret_question = "Does the October 2026 rent payment match the October 2026 lease? PrivateQuestion42"

    def mail_transport(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "GET" and body is None
        assert headers == {"Authorization": "Bearer syntheticToken"}
        assert all(value not in url for value in ("PrivateQuestion42", "412.30", "425.00", "430.50", "Amended"))
        contacts.append(url)
        result = {"id": "messageA", "raw": base64.urlsafe_b64encode(raw[0]).decode()} if "format=raw" in url else {"messages": [{"id": "messageA"}]}
        return 200, json.dumps(result).encode()

    def connect(sessions, **_kept):
        sessions.install("desktop-owner", MailCredentials("gmail", scope, monotonic() + 300, "syntheticToken", None), owner_current=lambda: True)
        return ProviderMailConnect(sessions)

    monkeypatch.setattr(app, "ProviderMailSearch", lambda: ProviderMailSearch(mail_transport))
    monkeypatch.setattr(app, "ProviderMailConnect", connect)
    owner = Ed25519PrivateKey.generate()
    c = build_config(tmp_path / "atlas", tmp_path / "private.sock", None)
    c.clients = ClientRegistry()
    c.clients.register("desktop-owner", owner.public_key(), owner=True)
    c.mail_public_clients = {"gmail": "synthetic.apps.googleusercontent.com"}
    c.records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), "f" * 40)}
    c.os_permissions.set("finance", "granted")
    c.runtime = RunScripted(
        {
            "lease": {"mode": "honest_all", "lang": "en", "answer": "The records differ.", "quotes": ["425.00", "412.30"]},
            "three": {"mode": "honest_all", "lang": "en", "answer": "The records differ.", "quotes": ["425.00", "430.50", "412.30"]},
        }
    )
    c.runtime.current = "lease"
    weights = c.data_dir / "models" / "primary-1"
    weights.mkdir(parents=True)
    (weights / "w.safetensors").write_bytes(b"w")
    ModelStore(weights.parent, c.manifest, c.model_record_key).import_model("primary-1")
    core = app.Core(c)
    prefix = "/v1/provider-mail/gmail/"

    def post(path, body):
        data = json.dumps(body).encode()
        headers = sign_request(owner, "desktop-owner", "POST", path, data, c.clock(), version="1.1")
        return core.api.handle(Request("POST", path, headers, data))

    try:
        assert post("/v1/consent", {"sources": ["finance"]}).status == 201
        refused = post(prefix + "search", {"query": "lease"})
        assert refused.status == 403 and not contacts  # a signed-in Gmail is still not read without the owner's mail consent
        assert post("/v1/consent", {"sources": ["mail"]}).status == 201
        core.indexes["finance"].scan()
        while core.indexes["finance"].run(20)["pending"]:
            pass
        match = json.loads(post(prefix + "search", {"query": "lease"}).body)
        chosen = {"ticket": match["ticket"], "position": 1}
        preview = json.loads(post(prefix + "preview", chosen).body)
        payload = chosen | {
            "question": secret_question,
            "domain": "finance",
            "grant_id": core.access.grant_id("finance"),
            "original_sha256": preview["original_sha256"],
        }
        assert post(prefix + "ask-with-domain", payload | {"text": "Pretended selected original."}).status == 400
        assert post(prefix + "ask-with-domain", payload | {"domain": "documents"}).status == 400
        with pytest.raises(RelayRefused, match="path_not_forwarded"):
            _declared(b"POST /v1/provider-mail/gmail/ask-with-domain HTTP/1.1\r\nHost: phone\r\nContent-Length: 2")
        response = post(prefix + "ask-with-domain", payload)
        assert response.status == 200 and len(contacts) == 4, response.body
        result = json.loads(response.for_delivery().body)
        assert result["status"] == "verified_quotes" and result["original_sha256"] == preview["original_sha256"]
        assert result["mail_quotes"] == ["425.00"] and result["domain_citations"][0]["quote"] == "412.30"
        local_file = "Amended October 2026 rent on the signed addendum is 430.50 EUR."
        local_sha = hashlib.sha256(local_file.encode()).hexdigest()
        assert post(prefix + "ask-with-domain", payload | {"document_text": local_file}).status == 400
        assert len(contacts) == 4
        c.runtime.current = "three"
        triplet = post(prefix + "ask-with-domain", payload | {"document_text": local_file, "document_sha256": local_sha})
        assert triplet.status == 200 and len(contacts) == 6, triplet.body
        joined = json.loads(triplet.for_delivery().body)
        assert joined["status"] == "verified_quotes" and joined["document_sha256"] == local_sha
        assert joined["document_quotes"] == ["430.50"] and joined["mail_quotes"] == ["425.00"]
        assert joined["domain_citations"][0]["quote"] == "412.30"
        c.runtime.current = "lease"
        assert set(core.indexes) == {"finance"} and not core.tasks.ids_in(("queued", "running", "completed"))
        complete = c.runtime.complete

        def change_during_answer(*args, **kwargs):
            result = complete(*args, **kwargs)
            raw[0] = raw[0].replace(b"425.00", b"430.00")
            return result

        c.runtime.complete = change_during_answer
        assert post(prefix + "ask-with-domain", payload).status == 409
        core.designation.withdraw("finance", "fixture-withdrawal")
        refusal = response.for_delivery()
        assert refusal.status == 403 and b"412.30" not in refusal.body and b"425.00" not in refusal.body
    finally:
        assert core.close()


@pytest.mark.parametrize("omit_file", [False, True])
def test_three_explicit_sources_need_independent_checked_quotes(omit_file):
    from atlas_core.reviewed_domain_ask import ReviewedDocument

    f = Fixture()
    message = "The invoice is due Monday."
    reviewed = ReviewedDocument(f.document, sha256_text(f.document))
    request = replace(f.request, text=message, digest=sha256_text(message), document=reviewed)

    class ThreeSourceModel:
        def generate(self, context):
            context.revalidate()
            by_kind = {p["evidence"]["source_type"]: p for p in context.passages}
            assert {k: v["text"] for k, v in by_kind.items()} == {"mail": message, "documents": f.document, "finance": f.record.text}
            citations = tuple({"evidence": p["evidence"], "quote": p["text"]} for k, p in by_kind.items() if k != "documents" or not omit_file)
            return ModelAnswer(message, citations, LanguageIn(detected="en", requested="en", confidence=0.95))

    ask = replace(f.ask, model=ThreeSourceModel())
    invalid = replace(request, document=replace(reviewed, digest="f" * 64))
    with pytest.raises(CoreError):
        ask.answer(invalid, lambda: f.active, provider_message=True)
    with pytest.raises(CoreError):
        ask.answer(request, lambda: f.active)
    assert f.calls == []
    answer, current = ask.answer(request, lambda: f.active, provider_message=True)
    assert f.calls == [("finance", request.question)] and current()
    assert answer["status"] == ("not_verified" if omit_file else "verified_quotes")
    assert answer["document_sha256"] == reviewed.digest and answer["original_sha256"] == request.digest
    assert answer["document_quotes"] == ([] if omit_file else [f.document])
    assert answer["file_quotes"] == ([] if omit_file else [message])
    assert [citation["quote"] for citation in answer["domain_citations"]] == ([] if omit_file else [f.record.text])
    f.grant = "re-granted"
    assert not current()


def test_quotes_beyond_the_shown_limit_are_counted_as_left_out_not_silently_dropped():
    from types import SimpleNamespace

    from atlas_core.reviewed_domain_ask import _report

    request = SimpleNamespace(domain="finance", digest="a" * 64, document=None)
    citations = [{"quote": "file says one", "evidence": {"source_type": "documents"}}]
    citations += [{"quote": f"finance line {n}", "evidence": {"source_type": "finance", "source_id": f"f{n}"}} for n in range(5)]
    report = _report(request, citations, "documents")
    assert report["status"] == "verified_quotes"
    assert len(report["domain_citations"]) == 2 and report["left_out"] == 3
    small = _report(request, citations[:2], "documents")
    assert "left_out" not in small


def test_a_search_with_more_passages_than_it_may_read_says_so():
    from types import SimpleNamespace

    from atlas_core.reviewed_domain_ask import _MAX_CANDIDATES, _ExplicitDomainRetriever

    joined = SimpleNamespace(domain="finance", originals=(), ids=set(), candidates_left_out=False, permitted=lambda: True)
    passages = [{"evidence": {"source_type": "finance", "source_id": f"f{n}"}} for n in range(_MAX_CANDIDATES + 1)]
    underlying = SimpleNamespace(search=lambda source_type, query: iter(passages))
    read = list(_ExplicitDomainRetriever(joined, underlying).search("finance", "rent"))
    assert len(read) == _MAX_CANDIDATES and joined.candidates_left_out is True
    joined.candidates_left_out = False
    few = SimpleNamespace(search=lambda source_type, query: iter(passages[:_MAX_CANDIDATES]))
    list(_ExplicitDomainRetriever(joined, few).search("finance", "rent"))
    assert joined.candidates_left_out is False
