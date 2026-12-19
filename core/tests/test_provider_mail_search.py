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
    with pytest.raises(OSError, match="mail_provider_unavailable"):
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
