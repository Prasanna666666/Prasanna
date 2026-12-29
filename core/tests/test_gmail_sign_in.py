"""Keychain-backed Gmail sign-in and provider disconnect tests over a fake Google transport."""

from __future__ import annotations

import base64
import email
import email.policy
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from atlas_core.gmail_sign_in import SECRET, GmailSignIn
from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import DesktopMailOAuth
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

CLIENT = "synthetic.apps.googleusercontent.com"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
NOW = 1_798_000_000_000  # a time in December 2026, in milliseconds
FIRST, SECOND, THIRD = (f"{(NOW + n) << 20:x}" for n in range(3))



def mail(subject: str, body: str, kind: str = "plain", date: str = "Mon, 21 Dec 2026 09:00:00 +0100") -> bytes:
    head = f"From: Sample Shop <shop@example.test>\r\nSubject: {subject}\r\n" + (f"Date: {date}\r\n" if date else "")
    return (head + f"MIME-Version: 1.0\r\nContent-Type: text/{kind}; charset=utf-8\r\n\r\n{body}").encode()



class Keychain(dict):
    def set(self, name, value):
        self[name] = value

    def delete(self, name):
        self.pop(name, None)



class Google:
    """Answers only the requests the adapter may make: token, list and one message."""

    def __init__(self, messages: dict[str, bytes]) -> None:
        self.messages, self.asked, self.tokens, self.down, self.refused, self.page = messages, [], 0, False, False, 2

    def __call__(self, method, url, headers, body, *, require_public, before_send, most=1_000_000):
        assert require_public and before_send()
        parts = urlsplit(url)
        self.asked.append((method, parts.path))
        if self.down:
            raise OSError("offline")
        if parts.hostname == "oauth2.googleapis.com":
            fields = parse_qs(body.decode())
            assert method == "POST" and parts.path == "/token" and fields["client_secret"] == ["syntheticSecret"]
            if self.refused:
                return 400, b'{"error":"invalid_grant"}'
            self.tokens += 1
            reply = {"scope": SCOPE, "access_token": f"access{self.tokens}", "expires_in": 3600, "token_type": "Bearer"}
            return 200, json.dumps({**reply, **({"refresh_token": "syntheticRenewal"} if "code" in fields else {})}).encode()
        assert method == "GET" and parts.hostname == "gmail.googleapis.com" and body is None
        if headers["Authorization"] != f"Bearer access{self.tokens}":
            return 401, b"{}"
        if parts.path.endswith("/profile"):
            return 200, b'{"emailAddress":"owner@example.test"}'
        if parts.path.endswith("/messages"):
            query = parse_qs(parts.query)
            names, start = sorted(self.messages, reverse=True), int(query.get("pageToken", ["0"])[0])
            more = {"nextPageToken": str(start + self.page)} if start + self.page < len(names) else {}
            return 200, json.dumps({"messages": [{"id": n, "threadId": n} for n in names[start : start + self.page]], **more}).encode()
        name = parts.path.rsplit("/", 1)[1]
        if name not in self.messages:
            return 404, b"{}"
        if "format=metadata" in parts.query:
            message = email.message_from_bytes(self.messages[name], policy=email.policy.default)
            headers = [{"name": key, "value": str(value)} for key, value in message.items()]
            return 200, json.dumps({"id": name, "internalDate": str(NOW), "payload": {"headers": headers}}).encode()
        if len(self.messages[name]) * 4 // 3 > most:
            raise OSError("connector_reply_too_large")
        raw = base64.urlsafe_b64encode(self.messages[name]).decode().rstrip("=")
        return 200, json.dumps({"id": name, "internalDate": str(NOW), "raw": raw}).encode()


@pytest.fixture
def google():
    return Google(
        {
            FIRST: mail("Boiler service", "The boiler service is on 12 January 2027."),
            SECOND: mail("Your order", "<style>p{color:red}</style><p>Order 4711 costs <b>EUR 25.00</b></p><script>x()</script>", "html"),
            THIRD: mail("Parcel", "It arrives tomorrow.", date=""),
        }
    )



def test_sign_in_renews_a_lapsed_access_and_surfaces_provider_failure(google):
    kept = GmailSignIn(Keychain(), transport=google)
    kept.keep(CLIENT, "syntheticSecret", "syntheticRenewal")
    first = kept.credentials()
    kept.lapsed()
    second = kept.credentials()
    assert first.access_token != second.access_token

    google.down = True
    kept.lapsed()
    with pytest.raises(OSError, match="offline"):
        kept.credentials()



def test_a_finished_sign_in_is_kept_only_in_the_keychain_and_removed_on_disconnect(google):
    chain = Keychain()
    kept = GmailSignIn(chain, transport=google)
    oauth = DesktopMailOAuth(transport=google, clock=lambda: 0.0, keep=kept.keep, client_secret="syntheticSecret")
    query = parse_qs(urlsplit(oauth.begin("owner", "gmail", CLIENT, 17530, current=lambda: True)).query)
    assert query["access_type"] == ["offline"] and "syntheticSecret" not in str(query)
    credentials = oauth.finish("owner", f"{query['redirect_uri'][0]}?state={query['state'][0]}&code=synthetic-code", current=lambda: True)
    assert credentials.refresh_token is None and json.loads(chain[SECRET])["refresh_token"] == "syntheticRenewal"
    connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch(google)), sign_in=kept)
    assert connect.resume("owner", owner_current=lambda: True)  # as after a restart: no browser, no typing
    assert connect.status("owner", "gmail", owner_current=lambda: True) == "connected" and connect.account("owner", "gmail") == "owner@example.test"
    google.asked.clear()
    connect._sessions.revoke_at_provider = lambda provider, token: True
    connect.disconnect("owner", "gmail")
    assert chain == {} and not connect.resume("owner", owner_current=lambda: True)



def test_a_keychain_that_refuses_leaves_gmail_connected_for_now_and_says_when_it_could_not_remove():
    class Refuses:
        def get(self, name):
            return None

        def set(self, name, value):
            raise RuntimeError("keychain")

        def delete(self, name):
            raise RuntimeError("keychain")

    kept = GmailSignIn(Refuses())
    kept.keep(CLIENT, "", "syntheticRenewal")
    assert not kept.kept() and kept.forget() is False
