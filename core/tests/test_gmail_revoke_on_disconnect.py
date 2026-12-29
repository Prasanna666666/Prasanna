"""MAIL-09: disconnect asks Google to end the grant first, then drops the local sign-in either way.

Synthetic tokens and a fake transport only: no account, no network.
"""

from urllib.parse import parse_qs

import pytest

from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
REVOKE = "https://oauth2.googleapis.com/revoke"
ALWAYS = lambda: True  # noqa: E731


class Google:
    """A fake provider for the revoke address only; every other request is a test failure."""

    def __init__(self, status: int = 200, error: type[Exception] | None = None) -> None:
        self.status, self.error = status, error
        self.calls: list[tuple] = []

    def __call__(self, method, path, headers, body, *, require_public, before_send):
        self.calls.append((method, path, headers, body, require_public))
        assert method == "POST" and path == REVOKE
        if self.error is not None:
            raise self.error("synthetic network failure")
        return self.status, b""


def connected(transport, refresh: str | None = "syntheticRefresh") -> ProviderMailConnect:
    sessions = ProviderMailSession(ProviderMailSearch(transport=transport))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticAccess", refresh), owner_current=ALWAYS)
    return ProviderMailConnect(sessions)


def test_disconnect_asks_google_to_end_the_grant_with_the_refresh_token_and_then_drops_the_sign_in():
    google = Google()
    connect = connected(google)
    assert connect.disconnect_revoking("owner", "gmail") == (True, True)
    assert len(google.calls) == 1
    method, path, headers, body, require_public = google.calls[0]
    assert (method, path, require_public) == ("POST", REVOKE, True)
    assert headers == {"Content-Type": "application/x-www-form-urlencoded"}
    assert parse_qs(body.decode()) == {"token": ["syntheticRefresh"]}
    assert connect.status("owner", "gmail", owner_current=ALWAYS) == "not_connected"


def test_without_a_refresh_token_the_access_token_is_the_one_sent():
    google = Google()
    connect = connected(google, refresh=None)
    assert connect.disconnect_revoking("owner", "gmail") == (True, True)
    assert parse_qs(google.calls[0][3].decode()) == {"token": ["syntheticAccess"]}


@pytest.mark.parametrize("failure", [{"error": OSError}, {"status": 400}, {"status": 500}])
def test_a_failed_revoke_still_drops_the_local_sign_in_and_is_reported(failure):
    google = Google(**failure)
    connect = connected(google)
    assert connect.disconnect_revoking("owner", "gmail") == (True, False)
    assert len(google.calls) == 1
    assert connect.status("owner", "gmail", owner_current=ALWAYS) == "not_connected"
    assert connect.disconnect("owner", "gmail") is True  # nothing left to revoke; a second disconnect is harmless


def test_no_sign_in_means_nothing_is_sent_to_google():
    google = Google()
    sessions = ProviderMailSession(ProviderMailSearch(transport=google))
    connect = ProviderMailConnect(sessions)
    assert connect.disconnect_revoking("owner", "gmail") == (True, True)
    assert google.calls == []


def test_another_owner_cannot_end_this_owners_grant_or_sign_in():
    google = Google()
    connect = connected(google)
    assert connect.disconnect_revoking("someone-else", "gmail") == (True, True)
    assert google.calls == []
    assert connect.status("owner", "gmail", owner_current=ALWAYS) == "connected"


def test_disconnect_route_does_not_claim_success_when_history_cleanup_is_not_durable():
    class RefusingDisconnect:
        def disconnect(self, owner, provider):
            return False

    sessions = ProviderMailSession(ProviderMailSearch(transport=Google()))
    from atlas_core.provider_mail_connect import DesktopMailPort

    port = DesktopMailPort({"gmail": "synthetic-client"}, sessions, RefusingDisconnect())
    with pytest.raises(OSError, match="mail_history_not_cleared"):
        port.request("owner", "gmail", "disconnect", {}, ALWAYS)
