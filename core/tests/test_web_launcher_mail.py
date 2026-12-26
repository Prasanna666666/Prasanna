"""MAIL-03, MAIL-04, MAIL-06, CON-01 and UC-027 through the website as `atlas_web.main` launches it: a real process on 127.0.0.1. Google and Gmail are
FAKES inside that process (synthetic mail, no network), the sender is a FAKE, and the Core is the real one over its signed socket."""

from __future__ import annotations

import re
import sys
import time
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from test_operations_api import OpsWorld
from test_web_launcher_drafts import BODY, FAKE_SENDER, SECURITY, launched

from atlas_core.connectors import MemorySecrets

CLIENT_ID = "123456789-synthetic.apps.googleusercontent.com"
# The fakes: Google's token reply, and Gmail's search and message replies. Every address asked for is written to a file. The attachment's text is
# read from a file, so the test can change the message at the "provider".
FAKE_GMAIL = """
import base64, json
from email.message import EmailMessage
from functools import partial
from pathlib import Path
from atlas_core.provider_mail_oauth import DesktopMailOAuth
import atlas_mail_web
folder = Path({folder!r})
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
def token(method, url, headers, body, *, require_public, before_send):
    return 200, json.dumps({{"scope": SCOPE, "access_token": "syntheticToken", "expires_in": 1800, "token_type": "Bearer"}}).encode()
def gmail(method, path, headers, body, *, require_public, before_send):
    with (folder / "asked.txt").open("a") as out:
        out.write(path + chr(10))
    if path.endswith("/users/me/profile"):
        return 200, json.dumps({{"emailAddress": "owner@example.invalid"}}).encode()
    if "/messages?" in path:
        return 200, json.dumps({{"messages": [{{"id": "idA1"}}]}}).encode()
    raw = EmailMessage()
    raw["Subject"], raw["From"], raw["To"] = "Papers", "Amy <amy@example.invalid>", "owner@example.invalid"
    raw["Date"] = "Mon, 02 Mar 2026 09:00:00 +0000"
    raw.set_content("The synthetic papers are attached.")
    raw.add_attachment((folder / "note.txt").read_bytes(), maintype="text", subtype="plain", filename="note.txt")
    raw.add_attachment(b"synthetic", maintype="application", subtype="octet-stream", filename="sheet.bin")
    return 200, json.dumps({{"id": "idA1", "raw": base64.urlsafe_b64encode(raw.as_bytes()).decode().rstrip("=")}}).encode()
atlas_web.ProviderMailSearch = partial(atlas_web.ProviderMailSearch, transport=gmail)
atlas_web.ProviderMailConnect = partial(atlas_web.ProviderMailConnect, new_oauth=lambda: DesktopMailOAuth(transport=token))
"""
QUALIFIED = "atlas_mail_web.ATTACHMENT_TEXT_QUALIFIED = True\n"  # what only the independent qualification may set in the product


@pytest.fixture
def fakes(tmp_path):
    (tmp_path / "note.txt").write_text("The zanzibar boiler costs EUR 40.\n", encoding="utf-8")
    security = SECURITY.format(python=sys.executable, store=str(tmp_path / "keychain.json"))
    return tmp_path, security, FAKE_GMAIL.format(folder=str(tmp_path))


def asked(tmp_path: Path) -> list[str]:
    log = tmp_path / "asked.txt"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def mail_asked(tmp_path: Path) -> list[str]:
    """Requests that read mail (message lists and messages). The profile request reads only the account address, so it is not counted."""
    return [path for path in asked(tmp_path) if not path.endswith("/users/me/profile")]


def sign_in(call) -> None:
    """The owner's own steps: the form, then Google's page (faked) returning to the loopback receiver."""
    status, location = call("POST", "/mail/connect", {"client_id": CLIENT_ID})
    assert status == 303 and location.startswith("https://accounts.google.com/")
    google = parse_qs(urlsplit(location).query)
    assert google["scope"] == ["https://www.googleapis.com/auth/gmail.readonly"]  # read only; no send scope is ever asked for
    assert "Waiting for Google" in card(call, "gmail")
    back = urlsplit(google["redirect_uri"][0])
    browser = HTTPConnection("127.0.0.1", back.port, timeout=10)
    browser.request("GET", back.path + "?" + urlencode({"state": google["state"][0], "code": "synthetic-code"}))
    assert browser.getresponse().status == 200
    browser.close()
    deadline = time.monotonic() + 10
    while "Waiting for Google" in card(call, "gmail"):
        assert time.monotonic() < deadline
        time.sleep(0.05)


def card(call, ident: str) -> str:
    return re.search(rf"<section class='card' id='{ident}'>.*?</section>", call("GET", "/connections")[1], re.S).group(0)


def test_uc027_the_launched_website_starts_with_nothing_connected_and_asks_no_provider(fakes):
    tmp_path, security, setup = fakes
    with launched(tmp_path, security, setup) as (call, _docs):
        assert "Mail is not connected on this computer" in call("GET", "/mail?q=zanzibar")[1]
        assert "Attachment text is off" in call("GET", "/mail/attachment?ticket=x&n=1&name=note.txt")[1]
        shown = card(call, "gmail")
        assert "<strong>Not connected</strong>" in shown and "href='/mail/connect'>Connect Gmail</a>" in shown and "Disconnect" not in shown
        assert "The Core is not connected, so apps connected through it cannot be listed." in call("GET", "/connections")[1]
        assert "Nothing was changed." in call("POST", "/connections/disconnect", {"connector": "home"})[1]
        assert mail_asked(tmp_path) == []


def test_mail_03_the_launched_website_connects_gmail_and_keeps_attachment_text_off_by_default(fakes):
    tmp_path, security, setup = fakes
    with launched(tmp_path, security, setup) as (call, docs):
        sign_in(call)
        shown = card(call, "gmail")
        assert "<strong>Connected</strong>" in shown and "Your mail, read only" in shown and "Nothing: Atlas cannot send, change or delete mail" in shown
        assert "Attachment text (off until its separate safety check has passed)" in shown and "none since" not in shown
        assert mail_asked(tmp_path) == []  # connecting and looking at the pages reads no mail
        page = call("GET", "/mail")[1]
        assert "name='attachments'" in page and "Attachment text is off" in page and mail_asked(tmp_path) == []
        assert "0 match(es) among 1 message(s) read" in call("GET", "/mail?q=zanzibar")[1]  # only the attachment holds the word, and it is not read
        found = call("GET", "/mail?q=papers&attachments=1")[1]
        assert "Gmail message ID idA1" in found and "attachment text was not searched" in found and "zanzibar" not in found
        ticket = re.search(r"ticket=([0-9a-f]+)", found).group(1)
        assert "Attachment text is off" in call("GET", f"/mail/attachment?ticket={ticket}&n=1&name=note.txt")[1]
        assert not (docs / ".atlas-attachment-text").exists()
        assert "not a valid day" in call("GET", "/mail?q=papers&since=2026-02-31")[1]

        done = call("POST", "/connections/gmail-disconnect", {})[1]

        assert "<h2>Receipt</h2><p>Gmail is disconnected." in done and "<strong>Not connected</strong>" in card(call, "gmail")
        sent = len(asked(tmp_path))
        assert "Mail is not connected on this computer" in call("GET", "/mail?q=papers")[1] and len(asked(tmp_path)) == sent


def test_uc027_the_launched_sign_in_names_the_google_account_on_the_card_and_disconnect_forgets_it(fakes):
    tmp_path, security, setup = fakes
    with launched(tmp_path, security, setup) as (call, _docs):
        sign_in(call)
        shown = card(call, "gmail")
        assert "Account: <strong>owner@example.invalid</strong>" in shown  # the address Google names for this sign-in, from the provider profile
        assert "Website sign-in: connected." in shown and "Core sign-in for answers: not reported by the Core." in shown

        call("POST", "/connections/gmail-disconnect", {})

        after = card(call, "gmail")
        assert "owner@example.invalid" not in after and "Account:" not in after
        assert "Last successful check: none recorded for Gmail." in after  # the disconnect forgot the account and its check time


def test_con_01_the_card_shows_the_address_a_check_was_made_for_also_after_a_restart(fakes):
    tmp_path, security, setup = fakes
    with launched(tmp_path, security, setup) as (call, _docs):
        sign_in(call)
        assert "Account: <strong>owner@example.invalid</strong>" in card(call, "gmail")  # while connected, the account line names it
    with launched(tmp_path, security, setup) as (call, _docs):
        shown = card(call, "gmail")
        assert "<strong>Not connected</strong>" in shown
        assert "made for <strong>owner@example.invalid</strong>, before restart; not connected since restart." in shown
        assert "Account:" not in shown  # history only: no current sign-in or account is claimed
        call("POST", "/connections/gmail-forget", {})
        assert "owner@example.invalid" not in card(call, "gmail")


def test_mail_03_and_04_with_attachment_text_qualified_it_is_searched_kept_encrypted_read_again_and_deleted(fakes):
    tmp_path, security, setup = fakes
    kept = tmp_path / "docs" / ".atlas-attachment-text"
    with launched(tmp_path, security, setup + QUALIFIED) as (call, _docs):
        sign_in(call)
        found = call("GET", "/mail?q=zanzibar")[1]
        assert "1 match(es) among 1 message(s) read" in found and "The zanzibar boiler costs EUR 40." in found
        assert "<li>sheet.bin: format not supported</li>" in found  # the other file is reported with its reason
        home = call("POST", "/chat", {"q": "emails about zanzibar", "also_gmail": "1"})[1]
        assert "The zanzibar boiler costs EUR 40." in home  # the same through the Home question box
        (stored,) = kept.glob("*.idx")
        assert b"zanzibar" not in stored.read_bytes() and stored.stat().st_mode & 0o077 == 0
        preview = re.search(r"/mail/attachment\?ticket=[0-9a-f]+&amp;n=1&amp;name=note.txt", found).group(0).replace("&amp;", "&")
        assert "<li>The zanzibar boiler costs EUR 40.</li>" in call("GET", preview)[1]
        assert "Not searched: format not supported." in call("GET", preview.replace("note.txt", "sheet.bin"))[1]

        (tmp_path / "note.txt").write_text("The zanzibar boiler now costs EUR 55.\n", encoding="utf-8")  # the message changed at the provider
        assert "now costs EUR 55." in call("GET", preview)[1]
        (again,) = kept.glob("*.idx")
        assert again == stored

        assert "Attachment text removed: 1 file(s)." in call("POST", "/mail/purge", {})[1] and list(kept.glob("*.idx")) == []
        call("GET", "/mail?q=zanzibar")
        assert len(list(kept.glob("*.idx"))) == 1
        call("POST", "/mail/disconnect", {})  # disconnecting takes the text it brought in with it
        assert list(kept.glob("*.idx")) == []
        assert "EUR 55" not in call("GET", preview)[1]


def test_mail_06_with_gmail_connected_only_an_approved_exact_message_goes_to_the_fake_sender_once(fakes):
    tmp_path, security, setup = fakes
    sent = tmp_path / "sent.txt"
    with launched(tmp_path, security, setup + FAKE_SENDER.format(sent=str(sent))) as (call, _docs):
        sign_in(call)
        assert "Send a draft you approved: asks you each time" in card(call, "gmail")
        page = call("POST", "/mail/draft", {"id": "", "to": "dana@example.invalid", "subject": "Boiler visit", "body": BODY})[1]
        draft = re.search(r"/mail/drafts\?id=(d[0-9a-f]+)", page).group(1)
        review = call("POST", "/mail/propose", {"draft": draft})[1]
        assert "dana@example.invalid" in review and BODY in review and not sent.exists()
        approval = re.search(r"name='approval' value='([^']+)'", review).group(1)
        assert "Sent." in call("POST", "/mail/approve", {"approval": approval})[1]
        assert "not waiting" in call("POST", "/mail/approve", {"approval": approval})[1]
    assert sent.read_text(encoding="utf-8").splitlines() == [repr((["dana@example.invalid"], "Boiler visit", BODY))]
    assert mail_asked(tmp_path) == []  # nothing about the message went to Gmail


class Weather:
    """A synthetic approved adapter."""

    def __init__(self):
        self.verdict, self.reads = "ok", []

    def check(self, credentials):
        return self.verdict if credentials["token"] == "synthetic-token" else "unauthorised"

    def read(self, scope, credentials):
        self.reads.append(scope)
        return {}


def test_con_01_the_launched_website_manages_a_service_of_the_real_core_from_its_card(fakes):
    tmp_path, security, setup = fakes
    adapter = Weather()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"weather": adapter})
    world.clock = lambda: datetime.now(UTC)  # the launched website signs with the real time
    world.clients.register("atlas-website", world.key.public_key(), owner=True)
    core = world.build()
    core.start()
    key = tmp_path / "owner.key"
    key.write_bytes(world.key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    key.chmod(0o600)
    try:
        with launched(tmp_path, security, setup, ("--core-socket", str(world.sock), "--core-key", str(key))) as (call, _docs):
            page = call("GET", "/connections")[1]
            assert "No app is connected." in page and page.count("id='weather'") == 1  # one card each
            offered = card(call, "weather")
            assert "An adapter registered in this copy of Atlas." in offered and "Read forecast" in offered
            fields = {"connector": "weather", "address": "https://example.invalid", "token": "synthetic-token", "read": "forecast"}
            assert "not connected" in call("POST", "/connections/connect", fields | {"token": "wrong"})[1]
            done = call("POST", "/connections/connect", fields)[1]
            assert "Weather for briefings: connected. The service answered at" in done and "synthetic-token" not in done
            linked = card(call, "weather")
            assert "<strong>Connected</strong>" in linked and "<li>Forecast</li>" in linked and "<li>Nothing</li>" in linked
            adapter.verdict = "unauthorised"  # the service takes the permission back
            assert "the check failed" in call("POST", "/connections/check", {"connector": "weather"})[1]
            assert "The service refused the sign-in." in card(call, "weather")
            assert "Weather for briefings: disconnected." in call("POST", "/connections/disconnect", {"connector": "weather"})[1]
            assert "<strong>Not connected</strong>" in card(call, "weather") and adapter.reads == []
    finally:
        world.close()
