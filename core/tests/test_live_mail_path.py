"""Live Gmail: resume from the kept sign-in, a safe provider query, one download per message and honest coverage. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from test_live_mail_evidence import Access, Clients, ProviderPort

from atlas_core.app import _Sources
from atlas_core.coverage import build_coverage
from atlas_core.live_mail_evidence import LiveMailEvidence, provider_query
from atlas_core.provider_mail_connect import DesktopMailPort, ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_session import ProviderMailSession


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_the_question_becomes_a_safe_or_query_of_its_content_words():
    asked = provider_query('When is my flight to "Lisbon"?\nfrom:someone OR label:x')

    assert asked.startswith("flight OR lisbon")
    assert not set(asked.split()) & {"when", "is", "my", "to"}
    assert not any(char in asked for char in '":\n')
    long = provider_query(" ".join(f"word{number}subject" for number in range(60)))
    assert 0 < len(long.encode()) <= 160 and not long.endswith("OR")
    assert provider_query("?!") == ""


class Mail:
    """The provider adapter's surface the session uses; every search is answered by an empty selection."""

    def __init__(self):
        self.searches = []

    def search(self, provider, token, scope, generation, phrase, *, current):
        self.searches.append(token)
        return type("Selection", (), {"choices": (), "partial": False, "provider": provider})()

    def account(self, provider, token, current):
        return None

    def revoke(self, provider, token):
        self.revoked = token
        return True


class SignIn:
    def __init__(self, clock):
        self.clock, self.stored, self.renewals = clock, True, 0

    def kept(self):
        return self.stored

    def lapsed(self):
        pass

    def credentials(self):
        self.renewals += 1
        return MailCredentials("gmail", "scope", self.clock.now + 3600, f"access-{self.renewals}", "refresh")

    def refresh_token(self):
        return "refresh" if self.stored else None

    def forget(self):
        self.stored = False
        return True


def _connected():
    clock, mail = Clock(), Mail()
    sessions = ProviderMailSession(mail, clock=clock)
    sign_in = SignIn(clock)
    connect = ProviderMailConnect(sessions, sign_in=sign_in)
    return clock, mail, sign_in, connect, DesktopMailPort({"gmail": "client"}, sessions, connect)


def test_status_and_search_resume_the_kept_sign_in_after_a_restart_and_after_the_hour():
    clock, mail, sign_in, _connect, port = _connected()

    assert port.request("owner", "gmail", "status", {}, lambda: True)[0]["status"] == "connected"
    port.request("owner", "gmail", "search", {"query": "flight"}, lambda: True)
    assert sign_in.renewals == 1
    clock.now += 4000
    port.request("owner", "gmail", "search", {"query": "flight"}, lambda: True)
    assert mail.searches == ["access-1", "access-2"]


def test_disconnect_ends_the_kept_grant_and_nothing_resumes_it():
    clock, mail, sign_in, connect, port = _connected()
    before = connect.link_stamp("owner", "gmail", owner_current=lambda: True)
    clock.now += 4000

    assert connect.disconnect_revoking("owner", "gmail") == (True, True)
    assert mail.revoked == "refresh"
    assert connect.link_stamp("owner", "gmail", owner_current=lambda: True) is None and before is not None
    with pytest.raises(OSError, match="mail_connection_unavailable"):
        port.request("owner", "gmail", "search", {"query": "flight"}, lambda: True)
    assert sign_in.renewals == 0


def test_a_disconnect_while_the_token_is_renewed_wins():
    _clock, _mail, sign_in, connect, _port = _connected()
    renew = sign_in.credentials

    def disconnected_meanwhile():
        connect.disconnect("owner", "gmail")
        return renew()

    sign_in.credentials = disconnected_meanwhile

    assert connect.resume("owner", owner_current=lambda: True) is False
    assert connect.link_stamp("owner", "gmail", owner_current=lambda: True) is None


def _live(port=None, access=None, clock=None):
    port, access, clock = port or ProviderPort(), access or Access(), clock or Clock()
    return port, access, clock, LiveMailEvidence(port, Clients(), access, ("gmail",), clock=clock)


def test_a_message_is_downloaded_once_and_its_citation_needs_no_network():
    port, _access, _clock, live = _live()
    passages = live.search("mail", "invoice")
    live.search("mail", "AC-21 invoice")
    sources = _Sources({})
    sources.set_live_mail(live)
    port.calls.clear()

    assert all(sources.get(passage["evidence"]["source_id"]) for passage in passages)
    assert port.calls == []


@pytest.mark.parametrize("change", ["grant", "regrant", "disconnect", "expiry"])
def test_the_snapshot_ends_with_its_grant_sign_in_or_time(change):
    port, access, clock, live = _live()
    source_id = live.search("mail", "invoice")[0]["evidence"]["source_id"]
    assert live.get(source_id) is not None

    if change == "grant":
        access.grants.pop("mail")
    elif change == "regrant":
        access.grants["mail"] = "mail-grant-2"
    elif change == "disconnect":
        port.stamp = None
    else:
        clock.now += 3601

    assert live.get(source_id) is None


def test_dashboard_mail_is_read_once_in_five_minutes_and_again_after_a_grant_change():
    port, access, clock, live = _live()
    first = live.list_useful_mail()
    live.list_mail_attachments()
    port.calls.clear()

    assert live.list_useful_mail() == first and live.list_mail_attachments()["state"] == "available"
    assert port.calls == []
    access.grants["mail"] = "mail-grant-2"
    live.list_useful_mail()
    assert "search" in port.calls
    port.calls.clear()
    clock.now += 301
    live.list_useful_mail()
    assert port.calls == ["search", "preview"]


def _coverage(live, source_type="mail"):
    return build_coverage((source_type,), {source_type: lambda: live.coverage(source_type)}, datetime.now(UTC))


@pytest.mark.parametrize("source_type", ["mail", "mail_attachment"])
def test_coverage_says_searched_limited_or_failed(source_type):
    port, _access, _clock, live = _live()
    live.search(source_type, "invoice")
    assert (_coverage(live, source_type)["state"], _coverage(live, source_type)["searched"]) == ("complete", 1)

    original = port.request

    def limited(owner, provider, operation, body, current):
        result, valid = original(owner, provider, operation, body, current)
        return (result | {"partial": True} if operation == "search" else result), valid

    port.request = limited
    live.begin_reading()
    live.search(source_type, "invoice")
    assert (_coverage(live, source_type)["state"], _coverage(live, source_type)["total"]) == ("partial", None)

    def failed(*_args):
        raise OSError("mail_provider_unavailable")

    port.request = failed
    live.begin_reading()
    assert live.search(source_type, "invoice") == []
    report = _coverage(live, source_type)
    assert report["state"] == "partial" and report["failed"] == [{"reason_code": "extraction_failed", "count": 1}]
