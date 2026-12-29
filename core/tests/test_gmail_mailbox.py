"""MAIL-09: the Gmail connector: the mail stays at Gmail and only what the model understood is kept. Over a fake Google. No network, no real account."""

from __future__ import annotations

import base64
import email
import email.policy
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from atlas_core.access import GRANTED, MISSING, AllowAll, PermissionEvidence
from atlas_core.gmail_mailbox import GmailMailbox, GmailPermission
from atlas_core.gmail_sign_in import SECRET, GmailSignIn
from atlas_core.mail import MailError, MailIndex, parse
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


@pytest.fixture
def sign_in(google):
    kept = GmailSignIn(Keychain(), transport=google)
    kept.keep(CLIENT, "syntheticSecret", "syntheticRenewal")
    return kept


def test_every_message_is_listed_in_pages_and_read_as_plain_fields(google, sign_in):
    box = GmailMailbox(sign_in, transport=google)
    first = box.list_page(None, 500)
    second = box.list_page(first.next_cursor, 500)
    assert [item.message_id for item in [*first.items, *second.items]] == [THIRD, SECOND, FIRST] and second.next_cursor is None
    assert first.items[0].date.startswith("2026-12")  # only an order hint: the newest is copied first
    assert parse(box.read(FIRST)).subject == "Boiler service"
    assert box.read(SECOND)["body"] == ""  # the index is never given a body
    said = box.words(SECOND, lambda: None)
    assert said.endswith("Subject: Your order\nOrder 4711 costs EUR 25.00")  # words only: no styles, scripts or tags
    assert parse(box.read(THIRD)).date.startswith("2026-12")  # no Date header: the time Gmail received it
    assert set(box.read(FIRST)) == {"message_id", "sender", "date", "subject", "body"}
    assert google.tokens == 1 and box.read("f" * 16) is None and box.read("../profile") is None


def test_an_ended_access_is_renewed_once_and_a_failed_look_is_never_an_empty_mailbox(google, sign_in):
    box = GmailMailbox(sign_in, transport=google)
    box.list_page(None, 500)
    google.tokens += 1  # Google now accepts only a newer access than the one in memory
    assert box.list_page(None, 500).items
    for broken in ("down", "refused"):
        setattr(google, broken, True)
        sign_in.lapsed()
        with pytest.raises(MailError, match="source_unavailable"):
            box.list_page(None, 500)
        setattr(google, broken, False)


def test_without_a_sign_in_there_is_no_permission_and_nothing_is_asked(google, sign_in):
    class Platform:
        def current(self, source_type):
            return PermissionEvidence(source_type, GRANTED, None)

    may = GmailPermission("mail", sign_in, Platform())
    assert may.current("mail").state == GRANTED and may.current("documents").state == GRANTED
    assert sign_in.forget() and may.current("mail").state == MISSING
    with pytest.raises(MailError):
        GmailMailbox(sign_in, transport=google).list_page(None, 500)
    assert google.asked == []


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


def test_no_mail_body_is_stored_and_what_the_model_understood_is_kept_until_the_mail_is_gone(tmp_path, google, sign_in):
    index = MailIndex(tmp_path / "mail.db", "ab" * 32, GmailMailbox(sign_in, transport=google), "mail", access=AllowAll())
    index.scan()
    assert index.run(10)["indexed_now"] == 3
    unread = {text.splitlines()[1]: (source, version, text) for source, version, text in index.not_understood(10)}
    source, version, text = unread["Subject: Boiler service"]
    assert "12 January 2027" in text  # fetched now, for the model
    index.keep_understood(source, version, ("appointment_travel", "Boiler service", "2027-01-12", None))
    stored = " ".join(str(value) for row in index._conn.execute("SELECT * FROM msgs") for value in tuple(row))
    assert "Boiler service" in stored and "12 January" not in stored and "4711" not in stored
    assert index.understood()[source][2] == "2027-01-12" and len(index.not_understood(10)) == 2
    google.asked.clear()
    del google.messages[SECOND]
    index.scan()
    assert index.run(10)["indexed_now"] == 0  # nothing new: no message is fetched again
    assert all(path.endswith("/messages") for _method, path in google.asked)
    assert index.search("mail", "boiler service") and not index.search("mail", "order")
    del google.messages[FIRST]
    index.scan()
    assert index.understood() == {}  # the mail is gone at Gmail, and so is what was learned from it
