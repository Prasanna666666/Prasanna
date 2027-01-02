"""Use only synthetic auth responses on loopback; the token exchange never reaches a real provider."""

import json
import socket
import threading
from time import monotonic, sleep
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_loopback import MailCallback, _callback
from atlas_core.provider_mail_oauth import DesktopMailOAuth
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

_HOST = "127.0.0.1:23456"
_QUERY = "/atlas/mail/callback?state=ownerFixture&code=secretFixture"


def _request(target, authority, *, method="GET", headers=()):
    return ("\r\n".join([f"{method} {target} HTTP/1.1", f"Host: {authority}", *headers]) + "\r\n\r\n").encode()


@pytest.mark.parametrize(
    "target, host, method, headers",
    [
        (_QUERY, "localhost:23456", "GET", ()),
        (_QUERY, _HOST, "POST", ()),
        (_QUERY, _HOST, "GET", ("Host: " + _HOST,)),
        (_QUERY, _HOST, "GET", ("Content-Length: 1",)),
        (_QUERY, _HOST, "GET", ("Expect: 100-continue",)),
        (_QUERY, _HOST, "GET", ("Transfer-Encoding: chunked",)),
        (_QUERY, _HOST, "GET", (" folded: value",)),
        (_QUERY + "&state=ownerFixture", _HOST, "GET", ()),
        (_QUERY + "&error=access_denied", _HOST, "GET", ()),
        (_QUERY.replace("ownerFixture", "someoneElse"), _HOST, "GET", ()),
        (_QUERY.replace("ownerFixture", "%C2%AA"), _HOST, "GET", ()),
        (_QUERY.replace("callback", "favicon.ico"), _HOST, "GET", ()),
        (_QUERY + "#fragment", _HOST, "GET", ()),
        ("http://" + _HOST + _QUERY, _HOST, "GET", ()),
    ],
)
def test_callback_rejects_unexpected_origin_framing_or_state(target, host, method, headers):
    assert _callback(_request(target, host, method=method, headers=headers), _HOST, "ownerFixture") is None


def _browser(raw, port):
    with socket.create_connection(("127.0.0.1", port), timeout=1.5) as channel:
        channel.sendall(raw)
        read = bytearray()
        while chunk := channel.recv(8192):
            read.extend(chunk)
    return bytes(read)


def _connected(harness):
    """The Mail grants that connecting an account gives, for a harness whose mail port is swapped in without the sign-in."""
    harness.api._restricted_grant = lambda source_type: "grant-" + source_type
    return harness


def _with_socket():
    try:
        return MailCallback()
    except PermissionError:
        pytest.skip("loopback TCP listener denied on this runner")


def test_only_the_owner_match_is_consumed_and_browser_does_not_get_private_data():
    callback = _with_socket()
    authority = f"127.0.0.1:{callback.port}"
    received = []
    worker = threading.Thread(target=lambda: received.append(callback.receive("ownerFixture", current=lambda: True, seconds=4)))
    worker.start()
    try:
        assert _browser(_request(_QUERY, "other.test"), callback.port).startswith(b"HTTP/1.1 400")
        success = _browser(_request(_QUERY, authority), callback.port)
        assert b"HTTP/1.1 200" in success and b"Cache-Control: no-store" in success and b"Referrer-Policy: no-referrer" in success
        assert b"secretFixture" not in success and b"ownerFixture" not in success
        worker.join(timeout=2)
        assert received == ["http://" + authority + _QUERY]
        with pytest.raises(OSError):
            _browser(_request(_QUERY, authority), callback.port)
    finally:
        callback.close()
        worker.join(timeout=4)


def test_oauth_timeout_and_withdrawal_close_the_prebound_loopback_socket():
    for active, wait in [(True, 0.02), (False, 50.0)]:
        callback = _with_socket()
        start = monotonic()
        with pytest.raises(OSError, match="mail_sign_in_callback_unavailable"):
            callback.receive("ownerFixture", current=lambda enabled=active: enabled, seconds=wait)
        assert monotonic() - start < 1.0
        with pytest.raises(OSError):
            _browser(_request(_QUERY, _HOST), callback.port)


@pytest.mark.parametrize("decision", ["approve", "deny", "cancel_during_exchange"])
def test_desktop_connection_from_prebound_callback_to_read_only_session(decision):
    probe = _with_socket()
    probe.close()
    contacts = []
    exchanging, done = threading.Event(), threading.Event()

    def fixture(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "POST"
        contacts.append(url)
        assert b"scope=https%3A%2F%2Fgraph.microsoft.com%2FMail.Read" in body and b"offline_access" not in body
        exchanging.set()
        if decision == "cancel_during_exchange":
            assert done.wait(timeout=3)
        return 200, json.dumps({"scope": "Mail.Read", "access_token": "fixture", "expires_in": 1800, "token_type": "Bearer"}).encode()

    sessions = ProviderMailSession(ProviderMailSearch())
    flow = ProviderMailConnect(sessions, new_oauth=lambda: DesktopMailOAuth(transport=fixture))
    provider = "outlook"

    def current():
        return True

    url = flow.begin("owner", provider, "00000000-0000-0000-0000-000000000001", owner_current=current)
    params = parse_qs(urlsplit(url).query)
    back = urlsplit(params["redirect_uri"][0])
    assert flow.status("owner", provider, owner_current=current) == "waiting"
    assert flow.status("other", provider, owner_current=lambda: False) == "unavailable"
    with pytest.raises(OSError, match="mail_sign_in_unavailable"):
        flow.begin("owner", provider, "00000000-0000-0000-0000-000000000001", owner_current=current)
    values = {"state": params["state"][0]}
    values.update({"error": "access_denied"} if decision == "deny" else {"code": "fixture"})
    assert back.port is not None
    response = _browser(_request(back.path + "?" + urlencode(values), back.netloc), back.port)
    assert response.startswith(b"HTTP/1.1 200")
    if decision == "cancel_during_exchange":
        try:
            assert exchanging.wait(timeout=2)
            flow.disconnect("owner", provider)
        finally:
            done.set()
    deadline = monotonic() + 2.0
    while flow.status("owner", provider, owner_current=current) == "waiting" and monotonic() < deadline:
        sleep(0.01)
    assert flow.status("owner", provider, owner_current=current) == ("connected" if decision == "approve" else "not_connected")
    assert len(contacts) == (0 if decision == "deny" else 1)
    assert sessions.connected("owner", provider) == (decision == "approve")
    flow.disconnect("owner", provider)
    assert flow.status("owner", provider, owner_current=current) == "not_connected"


def test_signed_desktop_api_never_exposes_tokens_or_revoked_mail_over_the_transport(tmp_path):
    import base64

    from conftest import World
    from test_api import CLIENT, Harness

    from atlas_core.provider_mail_connect import DesktopMailPort
    from atlas_core.provider_mail_oauth import MailCredentials

    seen = []
    original = b"Subject: Synthetic itinerary\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nOnly synthetic text here."

    def mailbox(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send()
        if method == "POST":  # the grant revocation on disconnect: Google's revoke address only, never a search or read
            assert url == "https://oauth2.googleapis.com/revoke" and body and body.startswith(b"token=")
            return 200, b""
        assert method == "GET" and body is None
        assert headers == {"Authorization": "Bearer syntheticToken"}
        seen.append(url)
        if "format=raw" in url:
            return 200, json.dumps({"id": "messageA", "raw": base64.urlsafe_b64encode(original).decode()}).encode()
        return 200, json.dumps({"messages": [{"id": "messageA"}], "nextPageToken": "ignored"}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(mailbox), clock=lambda: 0.0)
    sessions.install(
        CLIENT, MailCredentials("gmail", "https://www.googleapis.com/auth/gmail.readonly", 360, "syntheticToken", None), owner_current=lambda: True
    )
    port = DesktopMailPort({"gmail": "synthetic.apps.googleusercontent.com"}, sessions, ProviderMailConnect(sessions))
    (tmp_path / "owner").mkdir()
    (tmp_path / "guest").mkdir()
    h, guest = _connected(Harness(World(tmp_path / "owner", []))), _connected(Harness(World(tmp_path / "guest", []), owner=False))
    h.api._direct_mail = guest.api._direct_mail = port
    path = "/v1/provider-mail/gmail/"
    assert guest.json("POST", path + "search", {"query": "itinerary"}, version="1.1")[0] == 403
    assert h.json("POST", path + "search", {"query": "itinerary"}, version="1.1", sign=False)[0] == 401
    assert h.json("POST", path + "search?unexpected=1", {"query": "itinerary"}, version="1.1")[0] == 400
    assert h.json("POST", path + "search", {"query": "itinerary", "token": "ignored"}, version="1.1")[0] == 400
    assert h.json("POST", path + "status", {}, version="1.0")[0] == 404
    assert h.json("POST", "/v1/provider-mail/outlook/status", {}, version="1.1")[1] == {"status": "not_configured", "last_check": None, "account": None}
    assert seen == []
    status, results = h.json("POST", path + "search", {"query": "itinerary"}, version="1.1")
    assert status == 200 and results["count"] == 1 and results["partial"] is True and "messageA" not in repr(results)
    assert "subject" not in results and "Synthetic itinerary" not in repr(results)
    selected = {"ticket": results["ticket"], "position": 1}
    assert h.json("POST", path + "preview", {**selected, "position": 2}, version="1.1")[0] == 409
    response = h.call("POST", path + "preview", selected, version="1.1")
    assert response.status == 200 and json.loads(response.for_delivery().body)["text"].strip() == "Only synthetic text here."
    assert json.loads(response.for_delivery().body)["subject"] == "Synthetic itinerary"
    assert b"syntheticToken" not in response.body and len(seen) == 2
    assert h.json("POST", path + "disconnect", {}, version="1.1")[1] == {"status": "not_connected"}
    denied = response.for_delivery()
    assert denied.status == 403 and b"Only synthetic text" not in denied.body and b"Synthetic itinerary" not in denied.body
    assert h.json("POST", path + "preview", selected, version="1.1")[0] == 409 and len(seen) == 2


@pytest.mark.parametrize("target", ["/v1/provider-mail/gmail/status", "/v1/provider%2Dmail/outlook/search"])
def test_direct_mail_is_never_forwarded_by_the_private_phone_relay(target):
    from atlas_core.relay import RelayRefused, _declared

    with pytest.raises(RelayRefused, match="path_not_forwarded"):
        _declared(f"POST {target} HTTP/1.1\r\nHost: phone\r\nContent-Length: 2".encode())


def test_selected_provider_question_checks_original_uses_only_local_evidence_and_withholds_after_disconnect(tmp_path):
    import base64

    from conftest import World
    from test_api import CLIENT, Harness

    from atlas_core.attachment_answer import answer_provider_message
    from atlas_core.gate import ModelAnswer
    from atlas_core.provider_mail_connect import DesktopMailPort
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.values import LanguageIn

    original = [b"Content-Type: text/plain; charset=utf-8\r\n\r\nThe invoice total is 470.50 euros."]

    def mailbox(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "GET" and body is None
        if "format=raw" in url:
            return 200, json.dumps({"id": "messageA", "raw": base64.urlsafe_b64encode(original[0]).decode()}).encode()
        return 200, json.dumps({"messages": [{"id": "messageA"}]}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(mailbox), clock=lambda: 0.0)
    scope = "https://www.googleapis.com/auth/gmail.readonly"
    sessions.install(CLIENT, MailCredentials("gmail", scope, 360, "syntheticToken", None), owner_current=lambda: True)
    calls = []

    class LocalModel:
        mode = "exact"

        def generate(self, context):
            context.revalidate()
            (cited,) = context.passages
            assert cited["evidence"]["source_type"] == "mail" and cited["text"].strip() == "The invoice total is 470.50 euros."
            assert "syntheticToken" not in repr(context)
            calls.append(cited["text"])
            if self.mode == "mutate":
                original[0] = original[0].replace(b"470.50", b"600.00")
            if self.mode == "disconnect":
                sessions.disconnect(CLIENT, "gmail")
            answer = "9,999.99 euros" if self.mode == "unsupported" else cited["text"]
            return ModelAnswer(answer, ({"evidence": cited["evidence"], "quote": cited["text"]},), LanguageIn(detected="en", requested="en", confidence=0.95))

    h, model = _connected(Harness(World(tmp_path, []))), LocalModel()
    h.api._direct_mail = DesktopMailPort(
        {"gmail": "synthetic.apps.googleusercontent.com"},
        sessions,
        ProviderMailConnect(sessions),
        answer=lambda text, snap, attachments, question, current: answer_provider_message(text, snap, question, current, model, h.w.clock),
    )
    path = "/v1/provider-mail/gmail/"
    status, results = h.json("POST", path + "search", {"query": "invoice"}, version="1.1")
    assert status == 200 and results["count"] == 1
    selected = {"ticket": results["ticket"], "position": 1}
    status, preview = h.json("POST", path + "preview", selected, version="1.1")
    assert status == 200
    request = selected | {"question": "What is the invoice total?", "original_sha256": preview["original_sha256"]}
    old = original[0]
    original[0] = old.replace(b"470.50", b"600.00")
    assert h.json("POST", path + "ask", request, version="1.1")[0] == 409 and calls == []
    original[0] = old
    status, answer = h.json("POST", path + "ask", request, version="1.1")
    assert status == 200 and answer["status"] == "verified_quotes"
    assert answer["original_sha256"] == preview["original_sha256"] and [value.strip() for value in answer["quotes"]] == [old.decode().split("\r\n\r\n")[1]]
    model.mode = "unsupported"
    status, answer = h.json("POST", path + "ask", request, version="1.1")
    assert status == 200 and answer["status"] == "not_verified" and answer["quotes"] == []
    model.mode = "mutate"
    status, changed_during_model = h.json("POST", path + "ask", request, version="1.1")
    assert status == 409 and "470.50" not in repr(changed_during_model)
    original[0] = old
    model.mode = "disconnect"
    status, denied = h.json("POST", path + "ask", request, version="1.1")
    assert status == 403 and "470.50" not in repr(denied)
    assert h.w.retriever.calls == []


def test_picked_text_evidence_uses_only_exact_reviewed_bytes_and_is_not_available_to_phone(tmp_path):
    import hashlib

    from conftest import World
    from test_api import Harness

    from atlas_core.attachment_answer import answer_picked_text
    from atlas_core.gate import ModelAnswer
    from atlas_core.relay import RelayRefused, _declared
    from atlas_core.values import LanguageIn

    seen = []
    text = "The original bill is 50.80 euros."
    snap = hashlib.sha256(text.encode()).hexdigest()

    class LocalModel:
        def generate(self, context):
            (cited,) = context.passages
            context.revalidate()
            assert cited["evidence"]["source_type"] == "documents" and cited["text"] == text
            seen.append(cited)
            return ModelAnswer(text, ({"evidence": cited["evidence"], "quote": text},), LanguageIn(detected="en", requested="en", confidence=0.95))

    h = _connected(Harness(World(tmp_path, [])))
    guest = Harness(h.w, owner=False)
    model = LocalModel()
    h.api._picked_text_answer = guest.api._picked_text_answer = lambda text, digest, question, current: answer_picked_text(
        text, digest, question, current, model, h.w.clock
    )
    path = "/v1/picked-text/ask"
    payload = {"text": text, "original_sha256": snap, "question": "What is the total?"}
    assert guest.json("POST", path, payload, version="1.1")[0] == 403
    assert h.json("POST", path, {**payload, "text": "Rejected changed text."}, version="1.1")[0] == 400
    assert h.json("POST", path, {**payload, "text": "é" * 7_000}, version="1.1")[0] == 400
    assert seen == [] and not h.w.retriever.calls
    status, body = h.json("POST", path, payload, version="1.1")
    assert status == 200 and body == {"status": "verified_quotes", "original_sha256": snap, "quotes": [text]} and len(seen) == 1
    assert h.w.retriever.calls == []
    with pytest.raises(RelayRefused, match="path_not_forwarded"):
        _declared(b"POST /v1/picked-text/ask HTTP/1.1\r\nHost: phone\r\nContent-Length: 2")


def test_real_core_composes_mac_mail_flow_without_creating_a_mail_or_document_index(tmp_path, monkeypatch):
    import hashlib

    from core_factory import build_config
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_client import RunScripted

    from atlas_core import app
    from atlas_core.api import Request
    from atlas_core.identity import ClientRegistry, sign_request
    from atlas_core.models import ModelStore

    probe = _with_socket()
    probe.close()
    contacts = []
    opened = []
    older = "Invoice ORCHID original total is 675.50 euro."
    revised = "Invoice ORCHID revised total is 710.25 euro."
    question = "Which totals are listed for invoice ORCHID?"

    def fixture(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send()
        contacts.append((method, urlsplit(url).hostname))
        if method == "POST":
            result = {"scope": "Mail.Read", "token_type": "Bearer", "access_token": "fixture", "expires_in": 900}
        elif url.endswith("/$value"):
            assert headers == {"Authorization": "Bearer fixture"}
            assert not body and "710.25" not in url and revised not in str(headers)
            opened.append(urlsplit(url).path)
            assert url.endswith("/older/$value")
            return 200, ("Subject: Original invoice\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n" + older).encode()
        else:
            assert headers == {"Authorization": "Bearer fixture"}
            result = {"value": [{"id": "newer"}, {"id": "older"}]}
        return 200, json.dumps(result).encode()

    monkeypatch.setattr(app, "ProviderMailSearch", lambda: ProviderMailSearch(fixture))
    monkeypatch.setattr(
        app, "ProviderMailConnect", lambda sessions, **_kept: ProviderMailConnect(sessions, new_oauth=lambda: DesktopMailOAuth(transport=fixture))
    )
    key = Ed25519PrivateKey.generate()
    registry = ClientRegistry()
    registry.register("desktop-owner", key.public_key(), owner=True)
    config = build_config(tmp_path / "atlas", tmp_path / "private.sock", None)
    config.clients = registry
    config.mail_public_clients = {"outlook": "00000000-0000-0000-0000-000000000001"}
    model_dir = config.data_dir / "models" / "primary-1"
    model_dir.mkdir(parents=True)
    (model_dir / "w.safetensors").write_bytes(b"w")
    ModelStore(model_dir.parent, config.manifest, config.model_record_key).import_model("primary-1")
    runtime = RunScripted(
        {
            "offline": {"mode": "honest_all", "lang": "en", "answer": "The Maple Lantern invoice total is 14.27 EUR.", "quotes": ["14.27 EUR"]},
            "local": {"mode": "honest_all", "lang": "en", "answer": revised, "quotes": ["710.25 euro"]},
            "invoice": {"mode": "honest_all", "lang": "en", "answer": revised + " " + older, "quotes": ["710.25 euro", "675.50 euro"]},
        }
    )
    runtime.current = "invoice"
    config.runtime = runtime
    core = app.Core(config)

    def signed_call(action, payload, expected=200):
        path = action if action.startswith("/") else "/v1/provider-mail/outlook/" + action
        raw = json.dumps(payload).encode()
        headers = sign_request(key, "desktop-owner", "POST", path, raw, config.clock(), version="1.1")
        response = core.api.handle(Request("POST", path, headers, raw)).for_delivery()
        assert response.status == expected, response.body
        return json.loads(response.body)

    try:
        assert core.indexes == {} and contacts == []
        assert core.access.grant_id("mail") is None and core.access.grant_id("documents") is None
        runtime.current = "offline"
        sample = signed_call("/v1/ask/offline-sample", {})
        assert sample["status"] == "verified_quotes" and sample["quotes"] == ["14.27 EUR"]
        assert contacts == [] and core.indexes == {}
        runtime.current = "local"
        file_only = {"text": revised, "original_sha256": hashlib.sha256(revised.encode()).hexdigest(), "question": question}
        selected_result = signed_call("/v1/picked-text/ask", file_only)
        assert selected_result["status"] == "verified_quotes" and selected_result["quotes"] == ["710.25 euro"]
        assert contacts == [] and core.access.grant_id("documents") is None
        runtime.current = "invoice"
        assert signed_call("status", {}) == {"status": "not_connected", "last_check": None, "account": None}
        begin = signed_call("begin", {})["authorization_url"]
        assert contacts == []
        params = parse_qs(urlsplit(begin).query)
        back = urlsplit(params["redirect_uri"][0])
        assert back.port is not None
        values = urlencode({"code": "fixture", "state": params["state"][0]})
        assert _browser(_request(back.path + "?" + values, back.netloc), back.port).startswith(b"HTTP/1.1 200")
        deadline = monotonic() + 2.0
        while signed_call("status", {})["status"] == "waiting" and monotonic() < deadline:
            sleep(0.01)
        connected = signed_call("status", {})
        # owner rule: connecting is the consent to read, with no other step
        assert core.access.grant_id("mail") is not None and core.access.grant_id("mail_attachment") is not None
        assert connected == {"status": "connected", "last_check": connected["last_check"], "account": None}
        # the Mail screen routes: owner-only, over the Gmail copy; with no Gmail account they say so
        listed = signed_call("/v1/mail/list", {"view": "needs_you"})
        assert (listed["status"], listed["messages"]) == ("off", [])
        signed_call("/v1/mail/open", {"id": "m" + "0" * 24}, 404)
        signed_call("/v1/mail/attachment", {"id": "m" + "0" * 24, "part": "1"}, 404)
        signed_call("/v1/mail/list", {"view": "everything"}, 400)
        matches = signed_call("search", {"query": "invoice ORCHID"})
        assert matches["count"] == 2 and opened == []
        picked = {"ticket": matches["ticket"], "position": 2}
        preview = signed_call("preview", picked)
        assert preview["text"] == older and preview["subject"] == "Original invoice"
        changed = dict(
            picked, original_sha256=preview["original_sha256"], text=revised, question=question, document_sha256=hashlib.sha256(revised.encode()).hexdigest()
        )
        compared = signed_call("compare", changed)
        assert compared["status"] == "verified_quotes"
        assert compared["document_sha256"] == changed["document_sha256"] and compared["mail_sha256"] == preview["original_sha256"]
        assert compared["document_quotes"] == ["710.25 euro"] and compared["mail_quotes"] == ["675.50 euro"]
        assert signed_call("disconnect", {}) == {"status": "not_connected"}
        assert core.access.grant_id("mail") is None and core.access.grant_id("mail_attachment") is None
        assert signed_call("compare", changed, expected=403)["code"] == "source_denied"
        assert core.indexes == {} and len(contacts) == 5 and len(opened) == 3
        assert not list(config.data_dir.glob("mail.db*")) and not list(config.data_dir.glob("documents.db*"))
        assert not core.tasks.ids_in(("queued", "running", "completed")) and core.tasks.conversations() == []
    finally:
        assert core.close()


def test_compare_two_explicit_sources_keeps_the_file_local_and_requires_both_exact_quotes(tmp_path):
    import base64
    import hashlib

    from conftest import World
    from test_api import CLIENT, Harness

    from atlas_core.attachment_answer import compare_provider_and_picked_text
    from atlas_core.gate import ModelAnswer
    from atlas_core.provider_mail_connect import DesktopMailPort
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.values import LanguageIn

    document = "Private agenda: the invoice meeting is on Tuesday."
    document_sha = hashlib.sha256(document.encode()).hexdigest()
    message = "Provider reply: the invoice meeting is on Thursday."
    raw = [f"Subject: Untrusted preview label\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{message}".encode()]
    mail_scope = "https://www.googleapis.com/auth/gmail.readonly"
    contacts = []

    def fixture(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "GET" and body is None
        assert "Private agenda" not in repr((url, headers)) and "Tuesday" not in repr((url, headers))
        contacts.append(url)
        result = {"id": "messageA", "raw": base64.urlsafe_b64encode(raw[0]).decode()} if "format=raw" in url else {"messages": [{"id": "messageA"}]}
        return 200, json.dumps(result).encode()

    sessions = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: 0.0)
    sessions.install(CLIENT, MailCredentials("gmail", mail_scope, 360, "syntheticToken", None), owner_current=lambda: True)
    h = _connected(Harness(World(tmp_path, [])))

    class Model:
        mode = "both"
        calls = 0

        def generate(self, context):
            self.calls += 1
            context.revalidate()
            assert "Untrusted preview label" not in repr(context)
            assert [(p["evidence"]["source_type"], p["text"]) for p in context.passages] == [
                ("documents", document),
                ("mail", message),
            ]
            citations = tuple({"evidence": p["evidence"], "quote": p["text"]} for p in context.passages)
            if self.mode == "one":
                citations = citations[:1]
            if self.mode == "mutate":
                raw[0] = raw[0].replace(b"Thursday", b"Monday")
            if self.mode == "withdraw":
                sessions.disconnect(CLIENT, "gmail")
            return ModelAnswer(document, citations, LanguageIn(detected="en", requested="en", confidence=0.95))

    model = Model()
    h.api._direct_mail = DesktopMailPort(
        {"gmail": "synthetic.apps.googleusercontent.com"},
        sessions,
        ProviderMailConnect(sessions),
        compare=lambda mail, mail_sha, doc, doc_sha, question, current: compare_provider_and_picked_text(
            mail, mail_sha, doc, doc_sha, question, current, model, clock=h.w.clock
        ),
    )
    path = "/v1/provider-mail/gmail/"
    status, selection = h.json("POST", path + "search", {"query": "meeting"}, version="1.1")
    assert status == 200 and selection["count"] == 1
    chosen = {"ticket": selection["ticket"], "position": 1}
    status, preview = h.json("POST", path + "preview", chosen, version="1.1")
    assert status == 200
    both = chosen | {
        "question": "What do these say about the meeting?",
        "original_sha256": preview["original_sha256"],
        "text": document,
        "document_sha256": document_sha,
    }
    old_raw = raw[0]
    raw[0] = old_raw.replace(b"Thursday", b"Monday")
    assert h.json("POST", path + "compare", both, version="1.1")[0] == 409
    raw[0] = old_raw
    assert h.json("POST", path + "compare", both | {"text": "changed document"}, version="1.1")[0] == 400
    assert model.calls == 0
    status, answer = h.json("POST", path + "compare", both, version="1.1")
    assert status == 200 and answer == {
        "status": "verified_quotes",
        "document_sha256": document_sha,
        "mail_sha256": preview["original_sha256"],
        "document_quotes": [document],
        "mail_quotes": [message],
    }
    model.mode = "one"
    status, answer = h.json("POST", path + "compare", both, version="1.1")
    assert status == 200 and answer["status"] == "not_verified" and not answer["document_quotes"] and not answer["mail_quotes"]
    model.mode = "mutate"
    status, changed_during_model = h.json("POST", path + "compare", both, version="1.1")
    assert status == 409 and "Thursday" not in repr(changed_during_model) and "Tuesday" not in repr(changed_during_model)
    raw[0] = old_raw
    model.mode = "withdraw"
    status, answer = h.json("POST", path + "compare", both, version="1.1")
    assert status == 403 and "Tuesday" not in repr(answer) and "Thursday" not in repr(answer)
    assert h.w.retriever.calls == [] and len(contacts) == 11


@pytest.mark.parametrize("provider", ["gmail", "outlook"])
def test_signed_selected_message_can_list_attachments_then_preview_only_chosen_part(tmp_path, provider):
    import base64
    import json
    from email.message import EmailMessage

    from conftest import World
    from test_api import CLIENT, Harness
    from test_attachment_review_cli import _mixed_text_and_graphics

    from atlas_core.errors import CoreError
    from atlas_core.provider_mail_connect import DesktopMailPort, ProviderMailConnect
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_search import ProviderMailSearch
    from atlas_core.provider_mail_session import ProviderMailSession

    mail = EmailMessage()
    mail["Subject"] = "Mock itinerary"
    mail.set_content("Selected plain body.")
    mail.add_attachment("First exact document.", filename="one.txt")
    mail.add_attachment("Second exact document.", filename="two.txt")
    image = b"\x89PNG\r\n\x1a\nsynthetic attachment"
    mail.add_attachment(image, maintype="image", subtype="png", filename="receipt.png")
    pdf = _mixed_text_and_graphics()
    mail.add_attachment(pdf, maintype="application", subtype="pdf", filename="scanned-confirmation.pdf")
    raw = [mail.as_bytes()]
    seen = []

    def fixture(method, url, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "GET" and body is None
        seen.append(url)
        assert "messageB" not in url and all(word not in url for word in ("one.txt", "two.txt", "Second exact"))
        if provider == "outlook" and url.endswith("/messageA/$value"):
            return 200, raw[0]
        if provider == "gmail" and "format=raw" in url:
            return 200, json.dumps({"id": "messageA", "raw": base64.urlsafe_b64encode(raw[0]).decode()}).encode()
        key = "messages" if provider == "gmail" else "value"
        return 200, json.dumps({key: [{"id": "messageA"}, {"id": "messageB"}]}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: 0.0)
    scope = "https://www.googleapis.com/auth/gmail.readonly" if provider == "gmail" else "Mail.Read"
    sessions.install(CLIENT, MailCredentials(provider, scope, 360, "syntheticToken", None), owner_current=lambda: True)
    h = _connected(Harness(World(tmp_path, [])))
    h.api._direct_mail = DesktopMailPort(
        {provider: "synthetic-client"}, sessions, ProviderMailConnect(sessions), attachment_authority=lambda _owner, current: current
    )
    path = f"/v1/provider-mail/{provider}/"
    status, selection = h.json("POST", path + "search", {"query": "itinerary"}, version="1.1")
    assert status == 200 and selection["count"] == 2
    chosen = {"ticket": selection["ticket"], "position": 1}
    status, original = h.json("POST", path + "preview", chosen, version="1.1")
    assert status == 200 and "choices" not in original and "First exact" not in repr(original)
    exact = chosen | {"original_sha256": original["original_sha256"]}
    status, names = h.json("POST", path + "attachments", exact, version="1.1")
    assert status == 200 and names["choices"] == [
        {"part": "1", "name": "one.txt"},
        {"part": "2", "name": "two.txt"},
        {"part": "3", "name": "receipt.png"},
        {"part": "4", "name": "scanned-confirmation.pdf"},
    ]
    assert "scan_bytes" not in repr(names)
    assert "First exact" not in repr(names) and "Second exact" not in repr(names)
    status, preview = h.json("POST", path + "attachments", exact | {"part": "2"}, version="1.1")
    assert status == 200 and preview["status"] == "previewed" and preview["text"].strip() == "Second exact document."
    assert preview["partial"] is False and "First exact" not in repr(preview)
    status, image_preview = h.json("POST", path + "attachments", exact | {"part": "3"}, version="1.1")
    assert status == 200 and image_preview["image_scan"] is True and "scan_bytes" not in image_preview
    status, scan = h.json("POST", path + "attachments", exact | {"part": "3", "scan_page": 0}, version="1.1")
    assert status == 200 and scan["status"] == "scan_input" and scan["scan_page"] == 0
    assert scan["original_sha256"] == exact["original_sha256"] and scan["part"] == "3" and scan["format"] == ".png"
    assert base64.b64decode(scan["scan_bytes"]) == image
    assert h.json("POST", path + "attachments", exact | {"scan_page": 0}, version="1.1")[0] == 400
    assert h.json("POST", path + "attachments", exact | {"part": "3", "scan_page": 1}, version="1.1")[0] == 400
    status, pdf_preview = h.json("POST", path + "attachments", exact | {"part": "4"}, version="1.1")
    assert status == 200 and pdf_preview["scan_pages"] == [2] and "scan_bytes" not in pdf_preview
    assert h.json("POST", path + "attachments", exact | {"part": "4", "scan_page": 1}, version="1.1")[0] == 409
    status, pdf_scan = h.json("POST", path + "attachments", exact | {"part": "4", "scan_page": 2}, version="1.1")
    assert status == 200 and pdf_scan["scan_page"] == 2 and pdf_scan["format"] == ".pdf"
    assert base64.b64decode(pdf_scan["scan_bytes"]) == pdf
    held = h.call("POST", path + "attachments", exact | {"part": "1"}, version="1.1")
    assert held.status == 200 and held.delivery_guard is not None
    paired = _connected(Harness(World(tmp_path, []), owner=False))
    paired.api._direct_mail = h.api._direct_mail
    prior = len(seen)
    assert paired.json("POST", path + "attachments", exact, version="1.1")[0] == 403
    assert h.json("POST", path + "attachments", exact | {"part": "../1"}, version="1.1")[0] == 400
    assert prior == len(seen)
    assert h.json("POST", path + "attachments", exact | {"part": "0"}, version="1.1")[0] == 409
    raw[0] = raw[0].replace(b"Second exact", b"Revised exact")
    assert h.json("POST", path + "attachments", exact | {"part": "2"}, version="1.1")[0] == 409
    html = EmailMessage()
    html.set_content('<img src="https://invalid.example/never-load"> unrendered body', subtype="html")
    html.add_attachment("Attachment from HTML-only mail.", filename="html-invoice.txt")
    raw[0] = html.as_bytes()
    status, attached_only = h.json("POST", path + "preview", chosen, version="1.1")
    assert status == 200 and "attachment_only" not in attached_only  # an HTML-only mail is read as inert words: no link, nothing loaded
    assert attached_only["text"].strip() == "unrendered body"
    html_pick = chosen | {"original_sha256": attached_only["original_sha256"]}
    status, single_file = h.json("POST", path + "attachments", html_pick | {"part": "1"}, version="1.1")
    assert status == 200 and single_file["text"].strip() == "Attachment from HTML-only mail."
    assert all("invalid.example" not in url for url in seen)
    sessions.disconnect(CLIENT, provider)
    with pytest.raises(CoreError):
        held.delivery_guard()
    prior = len(seen)
    assert h.json("POST", path + "attachments", exact, version="1.1")[0] == 409 and prior == len(seen)
    assert h.w.retriever.calls == []


def test_representative_picked_document_answers_without_indexing_the_other_files(tmp_path, monkeypatch):
    from pathlib import Path

    from conftest import World
    from test_api import Harness

    from atlas_core.attachment_answer import answer_picked_text
    from atlas_core.evidence import sha256_text
    from atlas_core.gate import ModelAnswer
    from atlas_core.values import LanguageIn

    sources = tmp_path / "synthetic-docs"
    sources.mkdir()
    selected = sources / "doc-1399.txt"
    expected = "The original bill is 50.80 euros."
    for number in range(1_400):
        path = sources / f"doc-{number:04d}.txt"
        path.write_text(expected if path == selected else f"Unselected synthetic record {number}.", encoding="utf-8")
    opened = []
    original = Path.open

    def track(path, *args, **kwargs):
        if path.parent == sources:
            opened.append(path.name)
            assert path == selected, "The request must not open another document."
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    model_queries = []

    class LocalModel:
        def generate(self, context):
            context.revalidate()
            (cited,) = context.passages
            assert cited["text"] == expected and cited["evidence"]["source_type"] == "documents"
            model_queries.append(context.question)
            return ModelAnswer(expected, ({"evidence": cited["evidence"], "quote": expected},), LanguageIn(detected="en", confidence=0.95))

    h = _connected(Harness(World(tmp_path, [])))
    model = LocalModel()
    h.api._picked_text_answer = lambda text, digest, question, current: answer_picked_text(text, digest, question, current, model, h.w.clock)
    for question in ("What is the bill total?", "What total is stated?"):
        picked = selected.read_text(encoding="utf-8")
        payload = {"text": picked, "original_sha256": sha256_text(picked), "question": question}
        status, answer = h.json("POST", "/v1/picked-text/ask", payload, version="1.1")
        assert status == 200 and answer["status"] == "verified_quotes" and answer["quotes"] == [expected]
    assert opened == [selected.name, selected.name]
    assert model_queries == ["What is the bill total?", "What total is stated?"]
    assert h.w.retriever.calls == []


@pytest.mark.parametrize(
    ("fault", "expected_status", "expected_code"),
    [
        ("bad_query", 400, "invalid_request"),
        ("expired_link", 409, "conflict"),
        ("unreachable", 503, "network_unavailable"),
        ("malformed", 503, "network_unavailable"),
    ],
)
def test_signed_mail_search_names_failure_without_returning_data(tmp_path, fault, expected_status, expected_code):
    from conftest import World
    from test_api import CLIENT, Harness

    from atlas_core.provider_mail_connect import DesktopMailPort, ProviderMailConnect
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_search import ProviderMailSearch
    from atlas_core.provider_mail_session import ProviderMailSession

    calls = []

    def fixture(method, url, headers, body, *, require_public, before_send):
        assert method == "GET" and body is None and require_public and before_send()
        calls.append(True)
        if fault == "expired_link":
            return 401, b"private provider credential is not valid"
        if fault == "unreachable":
            raise OSError("private provider response")
        return 200, b"private malformed provider response"

    sessions = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: 0.0)
    sessions.install(CLIENT, MailCredentials("outlook", "Mail.Read", 60, "syntheticReadToken", None), owner_current=lambda: True)
    h = _connected(Harness(World(tmp_path, [])))
    h.api._direct_mail = DesktopMailPort({"outlook": "fixture-app"}, sessions, ProviderMailConnect(sessions))
    phrase = 'bad"phrase' if fault == "bad_query" else "private mail question"
    status, actual = h.json("POST", "/v1/provider-mail/outlook/search", {"query": phrase}, version="1.1")
    assert status == expected_status and actual["code"] == expected_code
    assert "private" not in repr(actual) and "syntheticReadToken" not in repr(actual) and "ticket" not in actual
    assert calls == ([] if fault == "bad_query" else [True])
    assert h.w.retriever.calls == []


def test_slow_provider_search_does_not_block_picked_document_or_deliver_after_disconnect(tmp_path, monkeypatch):
    """Both representative sources share the signed API; mail must not block local Ask."""
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path

    from conftest import World
    from test_api import CLIENT, Harness

    from atlas_core.attachment_answer import answer_picked_text
    from atlas_core.evidence import sha256_text
    from atlas_core.gate import ModelAnswer
    from atlas_core.provider_mail_connect import DesktopMailPort
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.values import LanguageIn

    mailbox = {f"fixture-{number:05d}" for number in range(26_000)}
    chosen_mail = "fixture-25999"
    folder = tmp_path / "synthetic-documents"
    folder.mkdir()
    chosen_doc = folder / "doc-1399.txt"
    expected = "The selected original totals 50.80 euros."
    for number in range(1_400):
        path = folder / f"doc-{number:04d}.txt"
        path.write_text(expected if path == chosen_doc else "Other synthetic document.", encoding="utf-8")
    opened = []
    original_open = Path.open

    def track_open(path, *args, **kwargs):
        if path.parent == folder:
            opened.append(path.name)
            assert path == chosen_doc
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track_open)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def fixture(method, url, headers, body, *, require_public, before_send):
        target = urlsplit(url)
        assert method == "GET" and body is None and require_public and before_send()
        assert target.hostname == "graph.microsoft.com" and target.path.endswith("/messages")
        assert parse_qs(target.query) == {"$search": ['"synthetic mail lookup"'], "$top": ["8"], "$select": ["id"]}
        assert "50.80" not in repr((url, headers))
        assert chosen_mail in mailbox
        calls.append("bounded search")
        entered.set()
        assert release.wait(5), "the test must release the fake provider"
        return 200, json.dumps({"value": [{"id": chosen_mail}], "@odata.nextLink": "unused"}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: 0.0)
    sessions.install(CLIENT, MailCredentials("outlook", "Mail.Read", 60, "syntheticReadToken", None), owner_current=lambda: True)
    h = _connected(Harness(World(tmp_path, [])))
    h.api._direct_mail = DesktopMailPort({"outlook": "fixture-app"}, sessions, ProviderMailConnect(sessions))

    class LocalModel:
        def generate(self, context):
            context.revalidate()
            (passage,) = context.passages
            assert passage["evidence"]["source_type"] == "documents" and passage["text"] == expected
            return ModelAnswer(expected, ({"evidence": passage["evidence"], "quote": expected},), LanguageIn(detected="en", confidence=0.95))

    h.api._picked_text_answer = lambda text, digest, question, current: answer_picked_text(text, digest, question, current, LocalModel(), h.w.clock)

    def signed(route, payload):
        response = h.call("POST", route, payload, version="1.1").for_delivery()
        return response.status, json.loads(response.body)

    def ask_document():
        text = chosen_doc.read_text(encoding="utf-8")
        return signed("/v1/picked-text/ask", {"text": text, "original_sha256": sha256_text(text), "question": "What is the total?"})

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            mail = pool.submit(signed, "/v1/provider-mail/outlook/search", {"query": "synthetic mail lookup"})
            try:
                assert entered.wait(3)
                doc = pool.submit(ask_document)
                status, verified = doc.result(timeout=3)
                assert status == 200 and verified["status"] == "verified_quotes" and verified["quotes"] == [expected]
                assert not mail.done(), "local Ask must complete while the provider remains blocked"
                disconnect = pool.submit(signed, "/v1/provider-mail/outlook/disconnect", {})
                assert disconnect.result(timeout=3) == (200, {"status": "not_connected"})
            finally:
                release.set()
            status, denied = mail.result(timeout=3)
        assert status == 409 and denied["code"] == "conflict" and "ticket" not in denied
        assert chosen_mail not in repr(denied)
        assert calls == ["bounded search"] and opened == [chosen_doc.name] and not h.w.retriever.calls
        assert not h.w.store.ids_in(("queued", "running", "completed"))
        assert not list(tmp_path.glob("mail.db*")) and not list(tmp_path.glob("documents.db*"))
    finally:
        h.w.store.close()
