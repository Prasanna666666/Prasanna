"""UC-027: the Gmail card names the account Google reports for the current sign-in, or says that Google did not name one.

Synthetic addresses and a fake Google transport only. The sign-in completion step is run with fake callback and token objects.
"""

from __future__ import annotations

import json

from atlas_core.provider_mail_connect import ProviderMailConnect, _SignIn
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
ADDRESS = "owner@example.test"
PROFILE = "https://gmail.googleapis.com/gmail/v1/users/me/profile"


class Google:
    """Answers the profile request with the address it is told to, or fails it."""

    def __init__(self, status: int = 200, body: bytes | None = None) -> None:
        self.status, self.body = status, body if body is not None else json.dumps({"emailAddress": ADDRESS}).encode()
        self.paths: list[str] = []

    def __call__(self, method, path, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "GET" and body is None
        self.paths.append(path)
        return self.status, self.body


def _credentials(token: str = "fixtureToken") -> MailCredentials:
    return MailCredentials("gmail", SCOPE, 10**12, token, None)


def _session(google: Google) -> ProviderMailSession:
    return ProviderMailSession(ProviderMailSearch(transport=google))


def test_the_provider_names_the_address_for_a_sign_in():
    google = Google()
    sessions = _session(google)
    sessions.install("owner", _credentials(), owner_current=lambda: True)
    sessions.learn_account("owner", "gmail", owner_current=lambda: True)

    assert sessions.account("owner", "gmail") == ADDRESS
    assert google.paths == [PROFILE]


def test_a_provider_that_does_not_name_an_address_leaves_the_account_unnamed():
    for google in (Google(status=500), Google(body=b"not json"), Google(body=json.dumps({"emailAddress": 7}).encode())):
        sessions = _session(google)
        sessions.install("owner", _credentials(), owner_current=lambda: True)
        sessions.learn_account("owner", "gmail", owner_current=lambda: True)

        assert sessions.account("owner", "gmail") is None
        assert sessions.connected("owner", "gmail")  # the sign-in itself is not undone by a silent profile


def test_another_owner_never_sees_the_account():
    sessions = _session(Google())
    sessions.install("owner", _credentials(), owner_current=lambda: True)
    sessions.learn_account("owner", "gmail", owner_current=lambda: True)

    assert sessions.account("someone-else", "gmail") is None


def test_disconnecting_forgets_the_account_and_a_new_sign_in_names_it_again():
    sessions = _session(Google())
    sessions.install("owner", _credentials(), owner_current=lambda: True)
    sessions.learn_account("owner", "gmail", owner_current=lambda: True)
    sessions.disconnect("owner", "gmail")
    assert sessions.account("owner", "gmail") is None

    sessions.install("owner", _credentials("second"), owner_current=lambda: True)
    assert sessions.account("owner", "gmail") is None  # not carried over before the provider is asked again
    sessions.learn_account("owner", "gmail", owner_current=lambda: True)
    assert sessions.account("owner", "gmail") == ADDRESS


def test_a_restart_leaves_no_account_and_no_connection():
    sessions = _session(Google())
    sessions.install("owner", _credentials(), owner_current=lambda: True)
    sessions.learn_account("owner", "gmail", owner_current=lambda: True)

    restarted = _session(Google())
    assert restarted.account("owner", "gmail") is None
    assert not restarted.connected("owner", "gmail")


class _Callback:
    def __init__(self) -> None:
        self.closed = False

    def receive(self, state, *, current):
        return "returned"

    def close(self) -> None:
        self.closed = True


class _OAuth:
    def __init__(self, credentials: MailCredentials) -> None:
        self._credentials = credentials

    def finish(self, owner, returned, *, current):
        return self._credentials

    def cancel(self, owner) -> None:
        return None


def test_a_completed_sign_in_asks_the_provider_for_its_account_once():
    google = Google()
    sessions = _session(google)
    connect = ProviderMailConnect(sessions)
    pending = _SignIn("owner", "gmail", _Callback(), _OAuth(_credentials()))
    connect._active = pending

    connect._complete(pending, "state", lambda: True)

    assert connect.status("owner", "gmail", owner_current=lambda: True) == "connected"
    assert connect.account("owner", "gmail") == ADDRESS
    assert google.paths == [PROFILE]


def test_a_sign_in_that_does_not_complete_asks_the_provider_for_nothing():
    google = Google()
    sessions = _session(google)
    connect = ProviderMailConnect(sessions)
    pending = _SignIn("owner", "gmail", _Callback(), _OAuth(_credentials()))
    connect._active = pending

    connect._complete(pending, "state", lambda: False)

    assert google.paths == []
    assert connect.account("owner", "gmail") is None


def test_the_gmail_card_shows_the_named_account_and_says_when_google_named_none():
    from atlas_connections_web import Gmail, _gmail_card

    named = _gmail_card(Gmail(site="connected", core="connected", account=ADDRESS))
    assert ADDRESS in named and "not named by Google" not in named

    unnamed = _gmail_card(Gmail(site="connected", core="connected", account=None))
    assert "not named by Google for this sign-in" in unnamed and ADDRESS not in unnamed


def test_the_gmail_card_escapes_the_account_it_shows():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(site="connected", core="connected", account="<b>x</b>@example.test"))
    assert "<b>x</b>" not in card and "&lt;b&gt;" in card
