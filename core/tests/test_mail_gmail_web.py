"""Gmail search on the local website (MAIL-09 in docs/REQUIREMENTS.md). Synthetic mail and a fake Gmail transport only: no real account, no network."""

import base64
import json
import sys
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_mail_gmail_web import read_page, search_page

from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
ALWAYS = lambda: True  # noqa: E731


def synthetic_raw(subject: str, body: str) -> str:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "sender@example.com"
    message["To"] = "owner@example.com"
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")


def make_connect(messages: dict[str, str], *, status: int = 200) -> ProviderMailConnect:
    """A connected fake Gmail: search returns the given ids; each id's raw message is served on fetch."""

    def transport(method, path, headers, body, *, require_public, before_send):
        if "/messages?" in path:
            return status, json.dumps({"messages": [{"id": i} for i in messages]}).encode()
        identity = path.split("/messages/")[1].split("?")[0]
        return status, json.dumps({"id": identity, "raw": messages[identity]}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(transport=transport))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    return ProviderMailConnect(sessions)


def test_a_search_lists_the_synthetic_messages_and_each_opens_as_text():
    connect = make_connect({"msg1": synthetic_raw("Synthetic subject", "Synthetic body text."), "msg2": synthetic_raw("Second", "Another line.")})
    page = search_page(connect, {"q": ["synthetic"]}).decode()
    assert "2 message(s) found" in page and "Message 1" in page and "Message 2" in page
    ticket = page.split("ticket=")[1].split("&amp;")[0]
    shown = read_page(connect, {"ticket": [ticket], "n": ["1"]}).decode()
    assert "Synthetic subject" in shown and "Synthetic body text." in shown


def test_a_message_the_owner_never_searched_for_is_refused():
    connect = make_connect({"msg1": synthetic_raw("A", "B")})
    search_page(connect, {"q": ["x"]})
    page = read_page(connect, {"ticket": ["nope"], "n": ["1"]}).decode()
    assert "Search again" in page


def test_no_connection_says_so_and_sends_nothing():
    sessions = ProviderMailSession(ProviderMailSearch(transport=lambda *a, **k: (200, b"{}")))
    page = search_page(ProviderMailConnect(sessions), {"q": ["synthetic"]}).decode()
    assert "Gmail is not connected on this computer" in page


def test_quotes_and_backslashes_are_refused_before_any_request():
    calls = []
    sessions = ProviderMailSession(ProviderMailSearch(transport=lambda *a, **k: calls.append(a) or (200, b"{}")))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    page = search_page(ProviderMailConnect(sessions), {"q": ['say "hi"']}).decode()
    assert "Use plain words" in page and calls == []


def test_a_provider_error_is_a_plain_message_not_a_body_dump():
    connect = make_connect({}, status=500)
    page = search_page(connect, {"q": ["synthetic"]}).decode()
    assert "Gmail could not complete that" in page and "syntheticToken" not in page


def test_an_empty_result_and_an_invalid_link_are_clear():
    connect = make_connect({})
    assert "No messages match" in search_page(connect, {"q": ["nothing"]}).decode()
    assert "not valid" in read_page(connect, {"ticket": [""], "n": ["1"]}).decode()
    assert "not valid" in read_page(connect, {"ticket": ["x"], "n": ["99"]}).decode()


def test_search_text_is_escaped_on_the_page():
    connect = make_connect({})
    page = search_page(connect, {"q": ["<b>x</b>"]}).decode()
    assert "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page
