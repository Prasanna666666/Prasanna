"""The Core-owned Gmail last-check history is sealed, survives restart and is shown by the single Gmail connection card.

Synthetic owner, token and clock only; no provider is reached (a fake transport answers the profile request)."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest

from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
ADDRESS = "owner@example.test"
WHEN = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)


class Google:
    def __call__(self, method, path, headers, body, *, require_public, before_send):
        return 200, json.dumps({"emailAddress": "owner@example.test"}).encode()


class Mailbox:
    """Synthetic provider: the profile, one message list and one message. Nothing is sent anywhere."""

    def __call__(self, method, path, headers, body, *, require_public, before_send):
        if path.endswith("/users/me/profile"):
            return 200, json.dumps({"emailAddress": "owner@example.test"}).encode()
        if "/messages?" in path:
            return 200, json.dumps({"messages": [{"id": "idA1"}]}).encode()
        raw = EmailMessage()
        raw["Subject"], raw["From"], raw["To"] = "Papers", "Amy <amy@example.invalid>", "owner@example.invalid"
        raw["Date"] = "Mon, 02 Mar 2026 09:00:00 +0000"
        raw.set_content("The synthetic papers are here.")
        return 200, json.dumps({"id": "idA1", "raw": base64.urlsafe_b64encode(raw.as_bytes()).decode().rstrip("=")}).encode()


def _credentials() -> MailCredentials:
    return MailCredentials("gmail", SCOPE, 10**12, "fixtureToken", None)


def _session(path, at: datetime = WHEN) -> ProviderMailSession:
    return ProviderMailSession(ProviderMailSearch(transport=Google()), history=path, wall=lambda: at)


def test_the_last_check_survives_a_restart_as_history_and_implies_no_link(tmp_path):
    path = tmp_path / "mail-checks.json"
    before = _session(path)
    before.install("owner", _credentials(), owner_current=lambda: True)

    after = _session(path)

    assert after.connected("owner", "gmail") is False
    assert after.last_ok("owner", "gmail") is None
    assert after.last_check("owner", "gmail") == (WHEN, True)


def test_a_check_while_connected_is_current_not_history(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)

    assert session.last_check("owner", "gmail") == (WHEN, False)
    assert session.last_ok("owner", "gmail") == WHEN


def test_a_search_moves_the_stored_time_forward(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    later = WHEN + timedelta(hours=2)
    session._wall = lambda: later  # the clock of the next answer from the provider
    session.search("owner", "gmail", "invoice", owner_current=lambda: True)

    assert _session(path).last_check("owner", "gmail") == (later, True)


def test_the_history_is_for_the_owner_who_connected_only(tmp_path):
    path = tmp_path / "mail-checks.json"
    _session(path).install("owner", _credentials(), owner_current=lambda: True)

    assert _session(path).last_check("someone-else", "gmail") == (None, False)


def test_disconnect_forgets_the_history(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session.disconnect("owner", "gmail")

    assert session.last_check("owner", "gmail") == (None, False)
    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_a_damaged_history_file_is_ignored(tmp_path):
    path = tmp_path / "mail-checks.json"
    path.write_text("{not json")

    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_a_failed_write_keeps_the_time_for_this_run_only(tmp_path):
    session = _session(tmp_path / "missing-folder" / "mail-checks.json")
    session.install("owner", _credentials(), owner_current=lambda: True)

    assert session.last_check("owner", "gmail") == (WHEN, False)


def _moving_session(path, clock: list[datetime]) -> ProviderMailSession:
    return ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=path, wall=lambda: clock[0])


def test_a_selected_read_moves_the_last_check_to_the_read(tmp_path):
    path = tmp_path / "mail-checks.json"
    clock = [WHEN]
    session = _moving_session(path, clock)
    session.install("owner", _credentials(), owner_current=lambda: True)
    clock[0] = WHEN + timedelta(hours=1)
    ticket, count, _ = session.search("owner", "gmail", "papers", owner_current=lambda: True)
    assert count == 1
    read_at = WHEN + timedelta(hours=2)
    clock[0] = read_at

    session.open("owner", ticket, 1, provider="gmail", owner_current=lambda: True, allow_attachment_only=True)

    assert session.last_ok("owner", "gmail") == read_at
    assert _moving_session(path, [read_at]).last_check("owner", "gmail") == (read_at, True)


def test_a_read_after_disconnect_records_no_check(tmp_path):
    path = tmp_path / "mail-checks.json"
    clock = [WHEN]
    session = _moving_session(path, clock)
    session.install("owner", _credentials(), owner_current=lambda: True)
    ticket, _, _ = session.search("owner", "gmail", "papers", owner_current=lambda: True)
    session.disconnect("owner", "gmail")
    clock[0] = WHEN + timedelta(hours=5)

    with pytest.raises(OSError):
        session.open("owner", ticket, 1, provider="gmail", owner_current=lambda: True, allow_attachment_only=True)

    assert session.last_check("owner", "gmail") == (None, False)
    assert _moving_session(path, [WHEN]).last_check("owner", "gmail") == (None, False)


def test_clearing_the_history_while_disconnected_removes_the_stored_time_only_for_its_owner(tmp_path):
    path = tmp_path / "mail-checks.json"
    _session(path).install("owner", _credentials(), owner_current=lambda: True)

    restarted = _session(path)
    restarted.forget_history("someone-else", "gmail")
    assert restarted.last_check("owner", "gmail") == (WHEN, True)

    restarted.forget_history("owner", "gmail")
    assert restarted.last_check("owner", "gmail") == (None, False)
    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_clearing_the_history_does_not_touch_a_connected_sign_in(tmp_path):
    session = _session(tmp_path / "mail-checks.json")
    session.install("owner", _credentials(), owner_current=lambda: True)

    session.forget_history("owner", "gmail")

    assert session.connected("owner", "gmail") and session.last_check("owner", "gmail") == (WHEN, False)


def test_the_card_for_a_core_only_sign_in_shows_one_connection_and_no_website_sign_in():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(core="connected"))

    assert "<strong>Connected</strong>" in card
    assert "Website sign-in" not in card and "Core sign-in for answers" not in card
    assert "Last successful check:" not in card and "Account:" not in card
    assert "Disconnect Gmail" in card


def test_the_card_escapes_the_stored_check_address_and_shows_none_when_none_was_named():
    from atlas_connections_web import Gmail, _gmail_card

    hostile = "<img src=x>@example.test"
    card = _gmail_card(Gmail(core="not_connected", core_last_check=(WHEN, True), core_account=hostile))
    assert "made for <strong>&lt;img src=x&gt;@example.test</strong>" in card and "<img" not in card
    assert "made for" not in _gmail_card(Gmail(core="not_connected", core_last_check=(WHEN, True)))
    assert "made for" not in _gmail_card(Gmail(core="not_connected", core_last_check=(None, False), core_account=hostile))


# UC-027 (Core side): the Core's own last-check time and account are sealed in its data folder and survive a Core restart.
CORE_KEY = bytes(range(32))


def _core_session(path, key=CORE_KEY) -> ProviderMailSession:
    from atlas_core.provider_mail_session import SealedFileHistory

    return ProviderMailSession(ProviderMailSearch(transport=Google()), history=SealedFileHistory(path, key), wall=lambda: WHEN)


def test_the_core_status_reply_after_a_restart_carries_the_sealed_time_and_account(tmp_path):
    from atlas_core import contracts
    from atlas_core.provider_mail_connect import DesktopMailPort, ProviderMailConnect

    path = tmp_path / "core-mail-checks.sealed"
    session = _core_session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session._accounts["gmail"] = ADDRESS
    session._remember("owner", "gmail", WHEN, ADDRESS)
    restarted = _core_session(path)

    body, _ = DesktopMailPort({"gmail": "fixture-client"}, restarted, ProviderMailConnect(restarted)).request("owner", "gmail", "status", {}, lambda: True)

    assert body == {"status": "not_connected", "last_check": WHEN.isoformat(), "account": ADDRESS}
    contracts.validate("DirectMailState", body, "1.1")
    raw = path.read_text(encoding="ascii")
    assert "owner" not in raw and ADDRESS not in raw and WHEN.isoformat() not in raw
    assert _core_session(path, key=bytes(32)).last_check("owner", "gmail") == (None, False)
    assert _core_session(tmp_path / "missing.sealed").last_check("owner", "gmail") == (None, False)


def test_a_check_that_cannot_be_stored_is_reported_on_the_status_reply_and_the_card(tmp_path):
    import atlas_mail_connect_web as gmail_web
    from atlas_connections_web import Gmail, _gmail_card

    from atlas_core import contracts
    from atlas_core.provider_mail_connect import DesktopMailPort, ProviderMailConnect

    (tmp_path / "blocked").write_text("a file where the folder should be", encoding="utf-8")
    session = _core_session(tmp_path / "blocked" / "checks.sealed")
    session.install("owner", _credentials(), owner_current=lambda: True)
    body, _ = DesktopMailPort({"gmail": "fixture-client"}, session, ProviderMailConnect(session)).request("owner", "gmail", "status", {}, lambda: True)

    assert body["last_check_saved"] is False and session.history_saved() is False
    contracts.validate("DirectMailState", body, "1.1")

    class Link:
        def mail(self, operation, body_):
            return body

    checked, account, unsaved = gmail_web.core_check(Link())
    card = _gmail_card(Gmail(core="connected", core_last_check=checked, core_account=account, history_unsaved=unsaved))
    assert "could not be saved" in card and "Last successful check:" in card


def test_the_single_core_owned_gmail_card_shows_its_time_and_account():
    import atlas_mail_connect_web as gmail_web
    from atlas_connections_web import Gmail, _gmail_card

    class Link:
        def mail(self, operation, body):
            return {"status": "not_connected", "last_check": WHEN.isoformat(), "account": ADDRESS}

    checked, account, unsaved = gmail_web.core_check(Link())
    assert (checked, account, unsaved) == ((WHEN, True), ADDRESS, False) and gmail_web.core_check(None) == ((None, False), "", False)
    card = _gmail_card(Gmail(core="not_connected", core_last_check=checked, core_account=account))
    assert card.count("Last successful check: ") == 1 and f"Last connected account: <strong>{ADDRESS}</strong>." in card
    assert "before restart; not checked since restart" in card and "Website sign-in" not in card


def test_a_connected_card_shows_the_address_its_last_check_was_made_for():
    """The single Core-owned card shows the account associated with its last successful check."""
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(core="connected", core_last_check=(WHEN, False), core_account="owner@example.test"))
    assert "Last successful check: " in card and "made for <strong>owner@example.test</strong>." in card
    assert "made for" not in _gmail_card(Gmail(core="connected", core_last_check=(WHEN, False)))
    assert "made for" not in _gmail_card(Gmail(core="connected", core_last_check=(None, False), core_account="owner@example.test"))
    hostile = "<img src=x>@example.test"
    card = _gmail_card(Gmail(core="connected", core_last_check=(WHEN, False), core_account=hostile))
    assert "<img" not in card and "made for <strong>&lt;img src=x&gt;@example.test</strong>" in card
