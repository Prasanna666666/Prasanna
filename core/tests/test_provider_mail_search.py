"""Exact optional provider search; only fake transport, synthetic content, no account enrollment."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from atlas_core.provider_mail_search import ProviderMailSearch

_MESSAGE = b"Subject: Itinerary\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nDeparture 14:30.\r\n"
_SCOPE = {"gmail": "https://www.googleapis.com/auth/gmail.readonly", "outlook": "Mail.Read"}
_ID = "fixture-message-1"


@pytest.mark.parametrize(("provider", "host"), [("gmail", "gmail.googleapis.com"), ("outlook", "graph.microsoft.com")])
def test_on_demand_uses_provider_search_then_fetches_one_selected_original(provider, host):
    seen = []

    def fixture(method, url, headers, payload, *, require_public, before_send):
        assert method == "GET" and payload is None and require_public and before_send()
        assert headers == {"Authorization": "Bearer syntheticReadToken"}
        target = urlsplit(url)
        assert target.hostname == host and target.scheme == "https"
        seen.append(target)
        if len(seen) == 1:
            if provider == "gmail":
                assert parse_qs(target.query) == {"q": ["Eindhoven & train"], "maxResults": ["8"], "includeSpamTrash": ["false"]}
                return 200, json.dumps({"messages": [{"id": _ID}], "nextPageToken": "ignored"}).encode()
            assert parse_qs(target.query) == {"$search": ['"Eindhoven & train"'], "$top": ["8"], "$select": ["id"]}
            return 200, json.dumps({"value": [{"id": _ID}], "@odata.nextLink": "https://outside.example/ignore"}).encode()
        if provider == "gmail":
            assert target.path.endswith("/" + _ID) and target.query == "format=raw"
            return 200, json.dumps({"id": _ID, "raw": base64.urlsafe_b64encode(_MESSAGE).decode().rstrip("=")}).encode()
        assert target.path.endswith("/" + _ID + "/$value") and not target.query
        return 200, _MESSAGE

    provider_port = ProviderMailSearch(fixture)
    current = lambda: True  # noqa: E731
    selected = provider_port.search(provider, "syntheticReadToken", _SCOPE[provider], "connected-1", "Eindhoven & train", current=current)
    assert selected.choices == (_ID,) and selected.partial
    assert len(seen) == 1
    with pytest.raises(OSError, match="mail_selection_changed"):
        provider_port.open(selected, "outside-result", "syntheticReadToken", _SCOPE[provider], "connected-1", current=current)
    with pytest.raises(OSError, match="mail_selection_changed"):
        provider_port.open(selected, _ID, "syntheticReadToken", _SCOPE[provider], "connected-2", current=current)
    checked = provider_port.open(selected, _ID, "syntheticReadToken", _SCOPE[provider], "connected-1", current=current)
    assert checked.message_id == _ID and checked.text == "Departure 14:30.\r\n" and checked.subject == "Itinerary"
    assert checked.original_sha256 == hashlib.sha256(_MESSAGE).hexdigest() and len(seen) == 2



def test_provider_access_stops_before_transport_or_delivery_and_never_uses_write_access():
    calls = []
    active = True

    def fixture(*args, before_send, **kwargs):
        nonlocal active
        assert before_send()
        calls.append(args[1])
        active = False
        return 200, b'{"value":[{"id":"message"}]}'

    port = ProviderMailSearch(fixture)
    with pytest.raises(OSError, match="mail_search_scope_unavailable"):
        port.search("outlook", "syntheticReadToken", "Mail.ReadWrite", "connected", "train", current=lambda: active)
    with pytest.raises(OSError, match="mail_connection_unavailable"):
        port.search("outlook", "syntheticReadToken", "Mail.Read", "connected", "train", current=lambda: active)
    with pytest.raises(OSError, match="mail_connection_unavailable"):
        port.search("outlook", "syntheticReadToken", "Mail.Read", "connected", "train", current=lambda: active)
    assert len(calls) == 1



def test_mail_session_selects_only_opaque_owner_tickets_and_fences_results_after_disconnect():
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_session import ProviderMailSession

    seen = []

    def fixture(method, url, headers, payload, *, require_public, before_send):
        assert require_public and before_send()
        seen.append(url)
        if url.endswith("/$value"):
            return 200, _MESSAGE
        return 200, b'{"value":[{"id":"fixture-message-1"},{"id":"fixture-message-2"}]}'

    session = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: 0.0)
    credential = MailCredentials("outlook", "Mail.Read", 1800, "privateFixtureToken", None)
    session.install("owner", credential, owner_current=lambda: True)
    ticket, count, _ = session.search("owner", "outlook", "train", owner_current=lambda: True)
    assert count == 2 and ticket != _ID and len(seen) == 1
    with pytest.raises(OSError, match="mail_selection_unavailable"):
        session.open("another", ticket, 1, owner_current=lambda: True)
    with pytest.raises(OSError, match="mail_selection_unavailable"):
        session.open("owner", _ID, 1, owner_current=lambda: True)
    opened, delivery = session.open("owner", ticket, 1, owner_current=lambda: True)
    assert opened.message_id == _ID and delivery() and len(seen) == 2
    session.disconnect("owner", "outlook")
    assert not delivery()
    with pytest.raises(OSError, match="mail_selection_unavailable"):
        session.open("owner", ticket, 1, owner_current=lambda: True)
    assert len(seen) == 2


@pytest.mark.parametrize(
    "header",
    [
        b"Subject: one\r\nSubject: two\r\n",
        b"Subject: " + b"a" * 257 + b"\r\n",
        b"Subject: =?utf-8?B?YWJj4oCucG5n?=\r\n",
    ],
)
def test_a_non_unique_oversized_or_direction_changing_subject_never_labels_mail(header):
    from atlas_core.attachment_review import read_plain_exported_message

    original = header + b"Content-Type: text/plain; charset=utf-8\r\n\r\nActual body."
    preview = read_plain_exported_message(original, include_subject=True)
    assert "subject" not in preview and preview["text"] == "Actual body."



def test_repeated_searches_evict_oldest_ticket_without_reusing_or_delivering_stale_results():
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_session import _MAX_SELECTIONS, ProviderMailSession

    def fake_mail(method, url, headers, payload, *, require_public, before_send):
        assert require_public and before_send()
        return (200, _MESSAGE) if url.endswith("/$value") else (200, b'{"value":[{"id":"fixture-message-1"}]}')

    session = ProviderMailSession(ProviderMailSearch(fake_mail), clock=lambda: 0.0)

    def current():
        return True

    session.install("owner", MailCredentials("outlook", "Mail.Read", 300, "fixture", None), owner_current=current)
    oldest, *_ = session.search("owner", "outlook", "oldest", owner_current=current)
    _, deliver_oldest = session.open("owner", oldest, 1, owner_current=current)
    assert deliver_oldest()
    tickets = [session.search("owner", "outlook", f"query {i}", owner_current=current)[0] for i in range(_MAX_SELECTIONS)]
    assert len(set(tickets)) == _MAX_SELECTIONS
    assert not session.may_deliver("owner", "outlook", oldest) and not deliver_oldest()
    with pytest.raises(OSError, match="mail_selection_unavailable"):
        session.open("owner", oldest, 1, owner_current=current)
    for ticket in (tickets[0], tickets[-1]):
        assert session.may_deliver("owner", "outlook", ticket)
        item, delivered = session.open("owner", ticket, 1, owner_current=current)
        assert delivered() and item.text.startswith("Departure")


@pytest.mark.parametrize(("provider", "host"), [("gmail", "gmail.googleapis.com"), ("outlook", "graph.microsoft.com")])
def test_representative_on_demand_mail_lookup_does_not_read_an_inbox(tmp_path, monkeypatch, provider, host):
    """Treat the mailbox as a large provider-side collection, not an Atlas index."""
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_session import ProviderMailSession

    monkeypatch.chdir(tmp_path)
    # Synthetic IDs owned by the fake provider, never materialized in Atlas.
    mailbox = {f"fixture-{message:05d}" for message in range(26_000)}
    chosen = "fixture-25999"
    calls = []
    withdraw_on_open = False

    def current():
        return True

    def fixture(method, url, headers, payload, *, require_public, before_send):
        target = urlsplit(url)
        assert method == "GET" and target.hostname == host and payload is None and require_public and before_send()
        assert headers == {"Authorization": "Bearer syntheticReadToken"}
        if target.path.endswith("/messages"):
            query = parse_qs(target.query)
            if provider == "gmail":
                assert query["maxResults"] == ["8"] and query["includeSpamTrash"] == ["false"]
                keyword = query["q"][0]
                reply = {"messages": [{"id": chosen}], "nextPageToken": "ignored"}
            else:
                assert query["$top"] == ["8"] and query["$select"] == ["id"]
                keyword = query["$search"][0].strip('"')
                reply = {"value": [{"id": chosen}], "@odata.nextLink": "outside-provider-page"}
            calls.append(("search", keyword))
            if keyword == "Unavailable":
                return 503, b""
            assert keyword in {"Cold selection", "Warm selection", "Withdrawal"} and chosen in mailbox
            return 200, json.dumps(reply).encode()
        calls.append(("original", chosen))
        if withdraw_on_open:
            session.disconnect("owner", provider)
        if provider == "gmail":
            assert target.path.endswith(f"/{chosen}") and target.query == "format=raw"
            return 200, json.dumps({"id": chosen, "raw": base64.urlsafe_b64encode(_MESSAGE).decode().rstrip("=")}).encode()
        assert target.path.endswith(f"/{chosen}/$value") and not target.query
        return 200, _MESSAGE

    session = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: 0.0)
    session.install("owner", MailCredentials(provider, _SCOPE[provider], 1800, "syntheticReadToken", None), owner_current=current)
    assert calls == []  # connect did not enumerate any of 26,000 messages
    original = hashlib.sha256(_MESSAGE).hexdigest()
    for word in ("Cold selection", "Warm selection"):
        ticket, count, partial = session.search("owner", provider, word, owner_current=current)
        assert count == 1 and partial
        selected, deliver = session.open("owner", ticket, 1, owner_current=current)
        assert deliver() and selected.original_sha256 == original and "14:30" in selected.text
    with pytest.raises(OSError, match="mail_provider_unavailable"):
        session.search("owner", provider, "Unavailable", owner_current=current)
    ticket, count, partial = session.search("owner", provider, "Withdrawal", owner_current=current)
    assert count == 1 and partial
    withdraw_on_open = True
    with pytest.raises(OSError, match="mail_connection_unavailable"):
        session.open("owner", ticket, 1, owner_current=current)
    assert not session.may_deliver("owner", provider, ticket)
    assert calls == [
        ("search", "Cold selection"),
        ("original", chosen),
        ("search", "Warm selection"),
        ("original", chosen),
        ("search", "Unavailable"),
        ("search", "Withdrawal"),
        ("original", chosen),
    ]
    assert list(tmp_path.iterdir()) == []  # the provider path did not create an index


@pytest.mark.parametrize(("link_lifetime", "elapsed", "linked"), [(30.0, 30.0, False), (200.0, 120.0, True)])
def test_expired_mail_link_and_result_do_not_return_if_the_clock_moves_back(link_lifetime, elapsed, linked):
    from atlas_core.provider_mail_oauth import MailCredentials
    from atlas_core.provider_mail_session import ProviderMailSession

    now = [0.0]
    requests = []

    def fixture(method, url, headers, payload, *, require_public, before_send):
        assert require_public and before_send()
        requests.append(url)
        return 200, b'{"value":[{"id":"fixture-message-1"}]}'

    session = ProviderMailSession(ProviderMailSearch(fixture), clock=lambda: now[0])
    session.install("owner", MailCredentials("outlook", "Mail.Read", link_lifetime, "privateFixtureToken", None), owner_current=lambda: True)
    ticket, count, _ = session.search("owner", "outlook", "synthetic", owner_current=lambda: True)
    assert count == 1 and session.may_deliver("owner", "outlook", ticket)

    now[0] = elapsed
    assert session.connected("owner", "outlook") is linked
    assert not session.may_deliver("owner", "outlook", ticket)
    now[0] = 0.0  # an already observed expiry does not revive credentials or result tickets
    assert session.connected("owner", "outlook") is linked
    assert not session.may_deliver("owner", "outlook", ticket)
    with pytest.raises(OSError, match="mail_selection_unavailable"):
        session.open("owner", ticket, 1, owner_current=lambda: True)
    assert len(requests) == 1



def test_batch_attachment_review_extracts_selected_text_with_one_original_fetch():
    from email.message import EmailMessage

    message = EmailMessage()
    message.set_content("The email body mentions an attached invoice.")
    message.add_attachment(
        b"Invoice number INV-204. Total due: 45.00 EUR.",
        maintype="text",
        subtype="plain",
        filename="invoice.txt",
    )
    original = message.as_bytes()
    requests = []

    def fixture(method, url, headers, payload, *, require_public, before_send):
        assert method == "GET" and payload is None and require_public and before_send()
        requests.append(url)
        if url.endswith("/messages"):
            return 200, json.dumps({"value": [{"id": _ID}]}).encode()
        assert url.endswith(f"/messages/{_ID}/$value")
        return 200, original

    port = ProviderMailSearch(fixture)
    selection = port.search("outlook", "syntheticReadToken", "Mail.Read", "generation-1", "invoice", current=lambda: True)
    result = port.attachments(
        selection,
        _ID,
        "syntheticReadToken",
        "Mail.Read",
        "generation-1",
        original_sha256=hashlib.sha256(original).hexdigest(),
        part=None,
        current=lambda: True,
        all_parts=True,
    )
    assert result["status"] == "reviewed"
    assert len(result["choices"]) == 1
    attachment = result["choices"][0]
    assert attachment["status"] == "previewed"
    assert attachment["name"] == "invoice.txt"
    assert "45.00 EUR" in attachment["text"]
    assert len(requests) == 2  # one bounded search and one original fetch, not one fetch per attachment



def test_batch_attachment_review_safety_checks_parts_beyond_the_fourth():
    from email.message import EmailMessage

    message = EmailMessage()
    message.set_content("Several attachments.")
    for index in range(4):
        message.add_attachment(f"safe-{index}".encode(), maintype="text", subtype="plain", filename=f"safe-{index}.txt")
    message.add_attachment(b"PK\x03\x04malicious", maintype="text", subtype="plain", filename="fifth.txt")
    raw = message.as_bytes()
    checked = []
    original_review = __import__("atlas_core.provider_mail_search", fromlist=["review_selected_attachment"]).review_selected_attachment

    def review(selection, **kwargs):
        checked.append(selection.part)
        return original_review(selection, **kwargs)

    import atlas_core.provider_mail_search as provider_module
    provider_module.review_selected_attachment = review
    try:
        result = provider_module._attachment_reply(raw, hashlib.sha256(raw).hexdigest(), None, lambda: True, all_parts=True)
    finally:
        provider_module.review_selected_attachment = original_review

    assert len(checked) == 5
    assert len(result["choices"]) == 5
    assert result["choices"][-1]["status"] == "unavailable"
    assert result["omitted"] == 0
